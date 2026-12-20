import definitions
import push2_python
import time
from controllers import push2_constants
from modes.live_record import RECORD_BUTTON, UNDO_BUTTON

TOGGLE_DISPLAY_BUTTON = push2_python.constants.BUTTON_USER
SETUP_BUTTON = push2_python.constants.BUTTON_SETUP
NOTE_BUTTON = push2_python.constants.BUTTON_NOTE
LAYOUT_BUTTON = push2_python.constants.BUTTON_LAYOUT
SCALE_BUTTON = push2_python.constants.BUTTON_SCALE
ADD_TRACK_BUTTON = push2_python.constants.BUTTON_ADD_TRACK
ADD_DEVICE_BUTTON = push2_python.constants.BUTTON_ADD_DEVICE
DEVICE_BUTTON = push2_python.constants.BUTTON_DEVICE
CLIP_BUTTON = push2_python.constants.BUTTON_CLIP
BROWSE_BUTTON = push2_python.constants.BUTTON_BROWSE
CONVERT_BUTTON = push2_python.constants.BUTTON_CONVERT
DOUBLE_LOOP_BUTTON = push2_python.constants.BUTTON_DOUBLE_LOOP
QUANTIZE_BUTTON = push2_python.constants.BUTTON_QUANTIZE
MUTE_BUTTON = push2_python.constants.BUTTON_MUTE
SESSION_BUTTON = push2_python.constants.BUTTON_SESSION
DELETE_BUTTON = push2_python.constants.BUTTON_DELETE
MIX_BUTTON = push2_python.constants.BUTTON_MIX

class MainControlsMode(definitions.PyshaMode):
    preset_selection_button_pressing_time = None   # (never set: see the TODO in on_button_released)
    button_quick_press_time = 0.400

    def activate(self):
        self.update_buttons()

    def deactivate(self):
        self.push.buttons.set_button_color(NOTE_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(LAYOUT_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(TOGGLE_DISPLAY_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(SETUP_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(ADD_TRACK_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(ADD_DEVICE_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(DEVICE_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(CLIP_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(MIX_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(RECORD_BUTTON, definitions.BLACK)
        self.push.buttons.set_button_color(UNDO_BUTTON, definitions.BLACK)

    def update_buttons(self):
        self.app.live_record.update_buttons()          # Record and Undo
        # Note: the sequencer. Layout: the keyboard, to play live
        for button, mode in ((NOTE_BUTTON, self.app.metro_sequencer_mode), (LAYOUT_BUTTON, self.app.melodic_mode)):
            if self.app.is_mode_active(mode):
                self.push.buttons.set_button_color(button, definitions.BLACK)
                self.push.buttons.set_button_color(button, definitions.WHITE)
            else:
                self.push.buttons.set_button_color(button, definitions.GRAY_DARK)

        # Mute button, to toggle display on/off
        if self.app.use_push2_display:
            self.push.buttons.set_button_color(TOGGLE_DISPLAY_BUTTON, definitions.WHITE)
        else:
            self.push.buttons.set_button_color(
                TOGGLE_DISPLAY_BUTTON, definitions.OFF_BTN_COLOR
            )

        # Settings button, to toggle settings mode
        if self.app.is_mode_active(self.app.settings_mode):
            self.push.buttons.set_button_color(SETUP_BUTTON, definitions.BLACK)
            self.push.buttons.set_button_color(
                SETUP_BUTTON,
                definitions.WHITE,
                animation=definitions.DEFAULT_ANIMATION,
            )
        else:
            self.push.buttons.set_button_color(SETUP_BUTTON, definitions.OFF_BTN_COLOR)

        # Device, Mix and Browse are tabs: the one on the display is bright, the
        # other two dim. The mixer opens over the presets.
        if self.app.is_mode_active(self.app.mixer_mode):
            shown = MIX_BUTTON
        elif self.app.is_mode_active(self.app.preset_selection_mode):
            shown = BROWSE_BUTTON
        else:
            shown = DEVICE_BUTTON
        for button in (DEVICE_BUTTON, MIX_BUTTON, BROWSE_BUTTON):
            self.push.buttons.set_button_color(
                button, definitions.WHITE if button == shown else definitions.OFF_BTN_COLOR)

        # Clip selection mode
        if self.app.is_mode_active(self.app.clip_selection_mode):
            self.push.buttons.set_button_color(SESSION_BUTTON, definitions.BLACK)
            self.push.buttons.set_button_color(
                SESSION_BUTTON,
                definitions.WHITE
            )
        else:
            self.push.buttons.set_button_color(SESSION_BUTTON, definitions.OFF_BTN_COLOR)


        # Mute mode
        if self.app.is_mode_active(self.app.mute_mode):
            self.push.buttons.set_button_color(MUTE_BUTTON, definitions.BLACK)
            self.push.buttons.set_button_color(
                MUTE_BUTTON,
                definitions.WHITE,
                animation=definitions.DEFAULT_ANIMATION,
            )
        else:
            self.push.buttons.set_button_color(MUTE_BUTTON, definitions.GRAY_DARK)


        # Menu mode
        if self.app.menu_mode.should_be_enabled():
            if self.app.is_mode_active(self.app.menu_mode):
                self.push.buttons.set_button_color(ADD_DEVICE_BUTTON, definitions.BLACK)
                self.push.buttons.set_button_color(
                    ADD_DEVICE_BUTTON,
                    definitions.WHITE,
                    animation=definitions.DEFAULT_ANIMATION,
                )
            else:
                self.push.buttons.set_button_color(
                    ADD_DEVICE_BUTTON,
                    definitions.OFF_BTN_COLOR,
                    push2_constants.ANIMATION_STATIC,
                )
        else:
            self.push.buttons.set_button_color(ADD_DEVICE_BUTTON, definitions.BLACK)

        # Engine selection (ADD TRACK): blinking while its menu is open
        if self.app.is_mode_active(self.app.engine_selection_mode):
            self.push.buttons.set_button_color(
                ADD_TRACK_BUTTON,
                definitions.WHITE,
                animation=definitions.DEFAULT_ANIMATION,
            )
        else:
            self.push.buttons.set_button_color(
                ADD_TRACK_BUTTON,
                definitions.OFF_BTN_COLOR,
                push2_constants.ANIMATION_STATIC,
            )

    def presets_showing(self):
        return self.app.is_mode_active(self.app.preset_selection_mode) == True

    def on_button_pressed(self, button_name):
        if self.app.live_record.on_button_pressed(button_name) is True:
            return True
        if button_name == NOTE_BUTTON:
            self.app.set_metro_sequencer_mode()
            self.app.pads_need_update = True
            self.app.buttons_need_update = True
            return True
        elif button_name == LAYOUT_BUTTON:
            # Its own button, so a stray press of Note can't leave the sequencer. It
            # doesn't go back either: each of the two always shows its own (#246)
            self.app.set_melodic_mode()
            self.app.pads_need_update = True
            self.app.buttons_need_update = True
            return True
        elif button_name == SCALE_BUTTON:
            # Open it from any page; on the page itself, close it
            if self.app.metro_sequencer_mode.show_scale_menu == True:
                self.app.metro_sequencer_mode.set_scale_menu(False)
            else:
                self.app.show_scale_page()
            return True
        elif button_name == MUTE_BUTTON:
            # (under the presets, it isn't showing: open it rather than close it)
            if self.app.is_mode_active(self.app.mute_mode) != True or self.presets_showing():
                self.app.set_mute_mode()
            else:
                self.app.set_metro_sequencer_mode()
            
            self.app.pads_need_update = True
            self.app.buttons_need_update = True
            return True
        
        elif button_name == SESSION_BUTTON:
            if self.app.is_mode_active(self.app.clip_selection_mode) != True or self.presets_showing():
                self.app.set_clip_selection_mode()
                self.app.pads_need_update = True
                self.app.buttons_need_update = True
            else:
                self.app.set_metro_sequencer_mode()
            self.app.pads_need_update = True
            self.app.buttons_need_update = True
            return True
        
        elif button_name == SETUP_BUTTON:
            self.app.toggle_and_rotate_settings_mode()
            self.app.buttons_need_update = True
            return True
        elif button_name == TOGGLE_DISPLAY_BUTTON:
            self.app.use_push2_display = not self.app.use_push2_display
            if not self.app.use_push2_display:
                self.push.display.send_to_display(
                    self.push.display.prepare_frame(
                        self.push.display.make_black_frame()
                    )
                )
            self.app.buttons_need_update = True
            return True
        elif button_name == BROWSE_BUTTON:
            if self.app.preset_selection_mode.should_be_enabled():
                self.app.toggle_preset_selection_mode()
                self.app.buttons_need_update = True
            return True
        elif button_name == ADD_TRACK_BUTTON:
            self.app.toggle_engine_selection_mode()
            return True
        elif button_name == MIX_BUTTON:
            self.app.toggle_mixer_mode()
            return True
        elif button_name == DEVICE_BUTTON:
            # Back to the synth's device pages: close the mixer and the preset
            # browser (the mixer can be open over the browser, so check both)
            if self.app.is_mode_active(self.app.mixer_mode):
                self.app.toggle_mixer_mode()
            if self.app.is_mode_active(self.app.preset_selection_mode):
                self.app.toggle_preset_selection_mode()
            self.app.buttons_need_update = True
            return True
        elif button_name == ADD_DEVICE_BUTTON:
            if self.app.menu_mode.should_be_enabled():
                self.app.toggle_menu_mode()
                self.app.buttons_need_update = True
            return True

    def on_button_released(self, button_name):
        if button_name == BROWSE_BUTTON:
            # TODO: the long press below never happens. Nothing sets
            # preset_selection_button_pressing_time when BROWSE is pressed
            # (on_button_pressed only toggles the browser), so it is always
            # None here and every release counts as a quick one. Decide what
            # holding BROWSE should do: record the press time in
            # on_button_pressed (then holding BROWSE opens the browser and
            # closes it again on release, via unset_preset_selection_mode), or
            # remove this block and preset_selection_button_pressing_time.
            # Decide if short press or long press
            pressing_time = self.preset_selection_button_pressing_time
            is_long_press = False
            if pressing_time is None:
                # Consider quick press (this should not happen pressing time should have been set before)
                pass
            else:
                if time.time() - pressing_time > self.button_quick_press_time:
                    # Consider this is a long press
                    is_long_press = True
                self.preset_selection_button_pressing_time = None

            if is_long_press:
                # If long press, deactivate preset selection mode, else do nothing
                self.app.unset_preset_selection_mode()
                self.app.buttons_need_update = True

            return True
