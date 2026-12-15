#!/bin/bash
#
# pack-image.sh: check, shrink and compress a built image for release.
# Linux only (it loop-mounts the image); needs sudo, xz and fstrim.
#
#   bash pack-image.sh IMAGE.img
#
# Writes IMAGE.img.xz and IMAGE.img.xz.sha256 next to the image, and keeps
# the image itself. Fails if the result is too big for a GitHub release.

set -euo pipefail

# GitHub release files must be under 2 GiB.
MAX_BYTES=$((2 * 1024 * 1024 * 1024))

die() { echo "pack-image.sh: $*" >&2; exit 1; }

[ $# -eq 1 ] || die "usage: $0 IMAGE.img"
image="$1"
[ -f "$image" ] || die "no such file: $image"

[ "$EUID" -eq 0 ] && sudo="" || sudo="sudo"

loop=""
root=""
cleanup() {
    if [ -n "$root" ]; then
        $sudo umount "$root" 2>/dev/null || true
        rmdir "$root" 2>/dev/null || true
    fi
    if [ -n "$loop" ]; then
        $sudo losetup -d "$loop" 2>/dev/null || true
    fi
}
trap cleanup EXIT

loop="$($sudo losetup --find --show --partscan "$image")"
$sudo udevadm settle || true
root="$(mktemp -d)"
# Partition 1 is /boot/firmware, partition 2 is the root filesystem.
$sudo mount "${loop}p2" "$root"

# sdm carries on when the setup script fails, which gives an image that is
# little more than stock Raspberry Pi OS. Never release one of those.
echo "Checking the image has everything Pushpin needs"
music_devices="home/pushpin/s/music_devices"
missing=0
for path in \
    "usr/bin/surge-xt-cli" \
    "usr/bin/puredata" \
    "usr/bin/pw-jack" \
    "usr/local/bin/overwitch-service" \
    "usr/local/lib/lv2/Airwindows.lv2/manifest.ttl" \
    "$music_devices/pushpin-groovebox/run.sh" \
    "$music_devices/pushpin-groovebox/engines/m2k/build/m2k-jack" \
    "$music_devices/environments/venv_pushpin_groovebox/bin/activate" \
    "home/pushpin/start_pushpin.sh" \
    "home/pushpin/.config/systemd/user/pushpin.service"; do
    # -L too: an absolute symlink points outside the mounted image.
    if ! $sudo test -e "$root/$path" && ! $sudo test -L "$root/$path"; then
        echo "  missing: /$path" >&2
        missing=1
    fi
done
# startup_screen.py goes by this link to show its first-boot page, so the app's
# (unprivileged) user has to be able to see it.
first_boot="etc/systemd/system/multi-user.target.wants/sdm-firstboot.service"
if ! sudo -u nobody test -L "$root/$first_boot"; then
    echo "  missing or not readable by everyone: /$first_boot" >&2
    missing=1
fi
[ "$missing" -eq 0 ] || die "the image is incomplete; see the build log above"

echo "Removing package caches"
# Safe to lose: "apt update" downloads the package lists again.
$sudo find "$root/var/cache/apt/archives" -name '*.deb' -delete
$sudo find "$root/var/lib/apt/lists" -type f ! -name lock -delete
$sudo rm -rf "$root/root/.cache/pip" "$root/home/pushpin/.cache/pip"

echo "Clearing free space"
# Deleted files leave their old contents behind, and xz would compress those
# too. Trimming a loop-mounted image turns its free blocks into zeros.
$sudo sync
$sudo fstrim -v "$root"
df -h "$root"

$sudo umount "$root"
rmdir "$root"
root=""
$sudo losetup -d "$loop"
loop=""

echo "Compressing"
rm -f "$image.xz" "$image.xz.sha256"
xz -9 -T0 --keep "$image"

# Checksum by bare file name, so "sha256sum -c" works wherever it's downloaded.
(cd "$(dirname "$image")" && name="$(basename "$image").xz" && sha256sum "$name" > "$name.sha256")

bytes="$(stat -c %s "$image.xz")"
summary="$(basename "$image").xz is $((bytes / 1024 / 1024)) MiB ($((bytes * 100 / MAX_BYTES))% of GitHub's 2 GiB file limit)"
echo "$summary"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    echo "$summary" >> "$GITHUB_STEP_SUMMARY"
fi
[ "$bytes" -lt "$MAX_BYTES" ] || die "too big for a GitHub release"
