import definitions
import push2_python
import os
import logging

log = logging.getLogger("clip_selection_mode")
from controllers import push2_constants
from sequencer.sequencer_metro import clip_filename

# log.setLevel(level=logging.DEBUG)


class ClipSelectionMode(definitions.PyshaMode):

    xor_group = "pads"

    clips = []
    last_pad_in_column_pressed = {}

    def initialize(self, settings=None):
        self.clips = [[False] * 8 for _ in range(8)]
        for idx, instrument_short_name in enumerate(
            self.get_all_distinct_instrument_short_names_helper()
        ):
            self.last_pad_in_column_pressed[instrument_short_name] = (0, idx)

    def new_instrument_selected(self):
        self.app.pads_need_update = True
        self.app.buttons_need_update = True

    def should_be_enabled(self):
        return True

    def list_clips(self):
        """Which clips have a saved file: clips[clip][column]. Asks for each
        track's own clip files instead of parsing every seq_metro_*.json name,
        where one unexpected file (a clip past 7, a name with "_") raised and
        hid every clip after it."""
        self.clips = [[False] * 8 for _ in range(8)]
        names = self.get_all_distinct_instrument_short_names_helper()
        for column, instrument_short_name in enumerate(list(names)[:8]):
            for clip in range(8):
                self.clips[clip][column] = os.path.exists(clip_filename(instrument_short_name, clip))

    def activate(self):
        # Every track's sequence into its clip first, so the grid shows it
        self.app.metro_sequencer_mode.save_sequences()
        self.list_clips()
        self.update_pads()

        self.push.buttons.set_button_color(
            push2_constants.BUTTON_DELETE, definitions.GRAY_DARK
        )

    def deactivate(self):
        self.app.push.pads.set_all_pads_to_color(color=definitions.BLACK)
        self.push.buttons.set_button_color(
            push2_constants.BUTTON_DELETE, definitions.BLACK
        )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_LEFT, definitions.BLACK
        )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_RIGHT, definitions.BLACK
        )
        self.app.buttons_need_update = True
        self.app.pads_need_update = True
        # self.save_all_presets_to_state()
        try:
            for idx, instrument_shortname in enumerate(self.app.instruments):
                instrument = self.app.instruments[instrument_shortname]

                instrument.update_current_devices()
        except Exception as e:
            pass

    def update_buttons(self):
        # One page of clips: nothing to page through
        self.push.buttons.set_button_color(push2_python.constants.BUTTON_LEFT, definitions.BLACK)
        self.push.buttons.set_button_color(push2_python.constants.BUTTON_RIGHT, definitions.BLACK)

    def update_pads(self):
        instrument_short_name = (
            self.app.instrument_selection_mode.get_current_instrument_short_name()
        )
        color_matrix = []
        for i in range(0, 8):
            row_colors = []
            for j in range(0, 8):
                instrument_info = self.app.instrument_selection_mode.instruments_info[j]
                instrument_short_name = instrument_info["instrument_short_name"]
                base_color = instrument_info["color"]
                if self.clips[i][j] == True:
                    cell_color = f"{base_color}_darker1"
                elif self.clips[i][j] == False:
                    cell_color = definitions.BLACK
                
                if (
                    i == self.last_pad_in_column_pressed[instrument_short_name][0]
                    and j == self.last_pad_in_column_pressed[instrument_short_name][1]
                ):
                    cell_color = base_color

                row_colors.append(cell_color)
            color_matrix.append(row_colors)
        self.push.pads.set_pads_color(color_matrix)

    def on_pad_pressed(self, pad_n, pad_ij, velocity):
        selected_pad_instrument_shortname = None
        for idx, instrument_short_name in enumerate(
            self.get_all_distinct_instrument_short_names_helper()
        ):
            if idx == pad_ij[1]:
                selected_pad_instrument_shortname = instrument_short_name

        sequencer = self.app.metro_sequencer_mode.instrument_sequencers[
            selected_pad_instrument_shortname
        ]
        last_pad_pressed = self.last_pad_in_column_pressed[selected_pad_instrument_shortname]
        # Keep the clip being left: switching used to drop its unsaved edits
        sequencer.save_state(clip=last_pad_pressed[0])

        self.last_pad_in_column_pressed[selected_pad_instrument_shortname] = pad_ij
        self.list_clips()
        self.update_pads()

        sequencer.load_state(clip=pad_ij[0])

        return True  # Prevent other modes to get this event

    def on_pad_released(self, pad_n, pad_ij, velocity):
        return True  # Prevent other modes to get this event

    def on_button_pressed(self, button_name):
        if button_name in (push2_python.constants.BUTTON_LEFT, push2_python.constants.BUTTON_RIGHT):
            return True  # (one page of clips: nothing to page through)

        elif button_name == push2_python.constants.BUTTON_PLAY:
            self.app.metro_sequencer_mode.toggle_playback()

        elif button_name == push2_python.constants.BUTTON_DELETE:
            instrument_short_name = (
                self.app.instrument_selection_mode.get_current_instrument_short_name()
            )
            sequencer = self.app.metro_sequencer_mode.instrument_sequencers[
                instrument_short_name
            ]
            last_pad_pressed = self.last_pad_in_column_pressed[instrument_short_name]
            sequencer.delete_state(clip=last_pad_pressed[0])
            self.clips[last_pad_pressed[0]][last_pad_pressed[1]] = False
            self.app.pads_need_update = True
