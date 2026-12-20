# Handover: releasing Pushpin 1.3

Written 2026-12-20 for whoever finishes the 1.3 release. Facts below were checked
in the repo or on the Pi unless they say otherwise. The checklist everyone works
from is issue #251. Delete this file before the release.

## What the maintainer has and hasn't approved

- **Don't release 1.3 without their approval.** Pushing any `v*` tag builds an
  image and publishes a GitHub release, so don't push a tag either.
- **Don't announce anything without their approval**, on Discord or anywhere.
- They had `release/1.3-prep` committed and pushed on 2026-12-20. It has no PR yet,
  and they haven't been asked for one.
- They were asked whether Zig may be downloaded (see "Browser demo") and haven't
  answered.
- #180 is **in** 1.3: they moved it back on 2026-12-20. #249 is out, in 1.4.

## Where things stand

| Item | State |
|---|---|
| #250, #246, #245, #256, #253, #179, #248, #247, #254 | Merged to `main` (last: PR #261, `2561f40`) and ticked in #251 |
| #180, web page served by the Pi | **Not started** |
| Cheat sheet | Done, on `release/1.3-prep` |
| Manual and guide | Read against 1.3's features, no changes needed. #180 will need adding |
| Discord announcement | Written and tested locally, on `release/1.3-prep`. Needs the webhook secret |
| Browser demo | **Not done.** Needs Zig to rebuild `m2k.wasm` |
| Tests on the Pi | **Not done.** The Pi didn't answer on the network on 2026-12-20 |
| Release notes | Not written |

Last test results, on this branch: 3836 unit tests passed and 10 skipped; the 15
master-worklet tests passed. The browser checks last ran on the code of PR #261:
42 passed.

## The branch

Branch `release/1.3-prep`, cut from `origin/main` at `2561f40`.
The local `main` and `dev` branches are far behind; use `origin/main`. `AGENTS.md`
says PRs target `dev`, but every PR for 1.2 and 1.3 went to `main`.

What it changes:

- `tools/cheatsheet/cheatsheet.html`, `docs/cheatsheet.pdf`, `docs/cheatsheet.png`:
  v1.3, a "New in 1.3" box, the copy and paste tips moved under the Push, two
  label overlaps fixed. Edit the HTML, then run `tools/cheatsheet/build.sh`.
- `.github/workflows/announce.yml` (new) and a note in `AGENTS.md`.
- `web/pyodide-spike/README.md`: the number of browser checks, now 42.
- `HANDOVER-1.3.md`: this file.

## Left to do, in order

### 1. #180: the web page

The issue is one sentence: manage the set over the network, for complex jobs such
as moving a patch plus its clip from one instrument to another. The plan in #251:
served by the Pi, off by default, starting with backup/restore and moving a sound
plus its clip between tracks. Nothing has been designed. Settle the first version
with the maintainer before building.

Useful starting points:

- `updater.USER_FILES` lists the saved files in the checkout. More is in
  `~/.local/state/pushpin-groovebox/` (`session.json`, `master-bus.json`,
  `m2k-reverb.json`), and the backup script below shows the rest.
- A file the app newly saves in the checkout must be added to
  `updater.USER_FILES`, or updates stop on it.
- Copying clips and presets between tracks already exists in
  `modes/clip_selection_mode.py` and `modes/preset_selection_mode.py`. A clip that
  moves to a track with another synth loses its parameter locks.
- A new apt package or service needs a higher `scripts/image/IMAGE_VERSION`, and
  then people have to reflash. 1.3 needs no reflash so far.
- Every image has the same login, so think about who on the network can reach it.

### 2. Browser demo

The demo's mono2k engine (`docs/demo/m2k.wasm`) is from 16 December, before the
bass fix in #252 (`engines/m2k/patches/0009-filter-cutoffs-in-hz.patch`).

1. Get Zig, once the maintainer agrees. The one proposed is
   `https://ziglang.org/download/0.17.1/zig-aarch64-macos-0.17.1.tar.xz`, 54 MB,
   SHA-256 `75f1bc7a1e9852f17ec9a0c1895f767c4ec56d46bc8a834920eece1d0359dd8d`.
   Which version built the current file isn't recorded.
2. `engines/m2k/build.sh`, then `ZIG=/path/to/zig engines/m2k/build_wasm.sh`.
3. `node --test web/pyodide-spike/test/m2k-wasm.test.mjs` and
   `node --test web/pyodide-spike/test/master-worklet.test.mjs`.
4. `python3 web/pyodide-spike/build.py`. It bundles `git ls-files`, so run
   `git add -N` on new files first.
5. Serve the repo root (`pyodide-spike` in `.claude/launch.json`, port 8413), open
   `/web/pyodide-spike/`, press *Forget saved state*, reload, and run
   `features()` as `web/pyodide-spike/README.md` describes. Expect 42 passed.
6. **Last, after #180 and any fixes:** commit, then
   `python3 web/pyodide-spike/publish.py`, check `docs/` on port 8411 at `/demo/`,
   and commit `docs/demo/` by itself.

The demo's About page shows the newest local tag without a hyphen. To make it say
v1.3.0, the tag has to exist locally while `publish.py` runs, before the real one
does: `git tag v1.3.0`, publish, `git tag -d v1.3.0`. Never push that one.

### 3. Tests on the Pi

Ask the maintainer to switch the Pi on, for its address, and when it may make
sound. Commands go through
`PUSHPIN_HOST=<address> scripts/diagnostics/diagnose.sh run '<command>'`.

It last ran the local tag `v1.2.2-master` (`23ddc1b`), the same code as `main`
after PR #261. Such tags have a hyphen, exist only on the Pi and aren't releases.

- **CPU load:** all eight tracks playing, with the master effects on. Known so
  far: the master effects take about 15 % of one core, and the Pi is about 90 %
  idle with nothing playing.
- **Timing:** the sequencer staying steady under that load, with 4-page clips.
- **Updating from 1.2.1:** not tested. `IMAGE_VERSION` and `requirements.txt` are
  unchanged since v1.2.1, but `engines/m2k` isn't, so the update rebuilds mono2k
  on the Pi. Check that clips (old ones load as one page) and sounds survive.
  Use a copy of the checkout, or a backup and the maintainer's OK.

To put a branch on the Pi, see "Installing a branch" below.

### 4. Finish the docs

Add #180 to `docs/index.html`, `docs/manual/manual.json` and the cheat sheet if
it has buttons. After changing `docs/assets/manual.js`, raise its `?v=` in
`docs/index.html`. `docs/` on `main` is the live website.

### 5. Release, only with approval

1. Merge the release PR to `main`, with the demo republished.
2. Write the notes, in the style of v1.2.0's: `gh release view v1.2.0`.
3. With approval: `git tag v1.3.0 <merge commit>`, `git push origin v1.3.0`. The
   image takes about 10 minutes and the release is **public as soon as it's
   built**, titled `v1.3.0` with generated notes.
4. Then give it its title and notes: `gh release edit v1.3.0 --title "Pushpin 1.3"
   --notes-file <file>`.
5. Check that the image is attached and that SW UPDATE on the Pi finds v1.3.0.
6. With separate approval: announce it (below). Tick and close #251.

## Announcing on Discord

`.github/workflows/announce.yml` is run by hand: GitHub, Actions, *Announce on
Discord*, Run workflow, tag `v1.3.0`. Releasing doesn't start it. It refuses
anything that isn't x.y.0, and a release that isn't published with its image. It
can only be run once it's on `main`. It pings nobody.

The maintainer has to make the channel's webhook and save its URL as the
repository secret `DISCORD_RELEASE_WEBHOOK`. It wasn't there on 2026-12-20. Never
ask for the URL in chat or put it in a file: anyone who has it can post.

## Installing a branch on the Pi

How every 1.3 change was tried. Push the branch first. Set `NEW` (a new tag with a
hyphen, like `v1.2.2-web`), `OLD` (`git describe --tags` on the Pi), `BRANCH`, `SHA`
(full) and `B` (a new folder under `~/pushpin-backups/`) at the top of each script,
and run them in order. Building mono2k can take minutes.

**Back up**, with Pushpin running, so Surge's live sounds are saved too:

```bash
set -eu
mkdir -p "$B/surge_live"     # stop if $B already exists
~/s/music_devices/environments/venv_pushpin_groovebox/bin/python - "$B/surge_live" <<'P'
import sys
from pythonosc.udp_client import SimpleUDPClient
for i in range(8):
    SimpleUDPClient("127.0.0.1", 1030 + i).send_message("/patch/save", f"{sys.argv[1]}/track_{i+1}")
P
sleep 3; cd ~
for p in "Documents/Surge XT" .local/share/pushpin .local/share/surge-data \
  s/music_devices/pushpin-groovebox .local/state/pushpin-groovebox; do
  [ -e "$p" ] && printf '%s\n' "$p"; done > "$B/list" || true
tar czf "$B/pushpin.tar.gz" --exclude=.git --exclude=vendor --exclude=update/m2k-source -T "$B/list"
```

**Prepare**, which leaves the running app alone:

```bash
set -eu
cd ~/s/music_devices/pushpin-groovebox
. ~/s/music_devices/environments/venv_pushpin_groovebox/bin/activate
git fetch -q --no-tags origin "$BRANCH"; [ "$(git rev-parse FETCH_HEAD)" = "$SHA" ]
git tag "$NEW" "$SHA"
python - "$NEW" "$OLD" <<'P'
import sys, updater
new, old = sys.argv[1:]; assert updater.current_tag() == old
updater.changes(new)   # raises if your files are in the way
assert updater.file_at("HEAD", "requirements.txt") == updater.file_at(new, "requirements.txt")
print(updater.build_m2k(new, updater.ROOT))
P
```

**Switch:**

```bash
set -eu
cd ~/s/music_devices/pushpin-groovebox
. ~/s/music_devices/environments/venv_pushpin_groovebox/bin/activate
systemctl --user stop pushpin
sha256sum scale_menu_metro.json seq_metro_*.json presets.json m2k_presets.json track_engines.json surge_state/* > "$B/after-stop.sha256"
python - "$NEW" "$OLD" <<'P'
import os, sys, updater
new, old = sys.argv[1:]
updater.Update(old, new, m2k=os.path.join(updater.work_dir(), "m2k-jack")).switch()
P
sha256sum -c --quiet "$B/after-stop.sha256" && echo "files unchanged"
systemctl --user start pushpin
```

**Check**, after 75 seconds: `systemctl --user show pushpin -p ActiveState,NRestarts`,
`pushpin-diag --summary`, and `journalctl --user -u pushpin` for errors.
"Could not configures notes MIDI input" and "Loop … is closed" are normal. No
`~/.local/state/pushpin-groovebox/update/trying.json` means the switch is confirmed;
after three failed starts the updater goes back by itself.

## Good to know

- Tests: `PYENV_VERSION=pushpin python -m pytest -q`, about 65 seconds.
- #179's filter and NAM ideas were left out on purpose.
- #249: drum synths were researched and the maintainer turned the options down.
  Don't start it again without being asked.
- Commit messages and PR text so far describe what changes for the player first.
