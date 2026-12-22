from __future__ import annotations

import math
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock

from oceanlab.domain.results import PlotSeries
from oceanlab.ui.plot import SpectrumPlot


SHIFT = 0x0001
CTRL = 0x0004


class PlotMouseTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("800x450")
        self.canvas = tk.Canvas(self.root, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.plot = SpectrumPlot(self.canvas)
        # Tk only dispatches synthetic mouse events to a mapped widget.
        self.root.update()
        self.assertTrue(self.canvas.winfo_ismapped())
        self.plot.set_data([400., 450., 500., 550., 600.], [10., 50., 30., 70., 25.],
                           "强度", preferred_y_bounds=(0., 100.))
        self.plot.draw()
        left, top, right, bottom = self.plot._plot_rect
        self.x = int(left + (right - left) * .72)
        self.y = int(top + (bottom - top) * .18)

    def tearDown(self):
        for pending in self.root.tk.call("after", "info"):
            self.root.tk.call("after", "cancel", pending)
        self.root.destroy()

    def wheel(self, state=0, delta=120, x=None, y=None):
        self.canvas.event_generate("<MouseWheel>", state=state, delta=delta,
                                   x=self.x if x is None else int(x), y=self.y if y is None else int(y))

    def spans(self):
        lo, hi = self.plot.current_x_bounds()
        bottom, top = self.plot.current_y_bounds()
        return round(hi - lo, 8), round(top - bottom, 8)

    def double_click(self, x, y):
        for start in (1100, 1200):
            self.canvas.event_generate("<ButtonPress-1>", x=int(x), y=int(y), time=start)
            self.canvas.event_generate("<ButtonRelease-1>", x=int(x), y=int(y), time=start + 20)

    def test_wheel_modifiers_anchor_off_center_and_return_to_original(self):
        original = tuple(self.plot.series)
        for state, spans in ((0, (160., 80.)), (CTRL, (160., 100.)), (SHIFT, (200., 80.))):
            with self.subTest(state=state):
                point = self.plot.data_at_pixel(self.x, self.y)
                self.wheel(state)
                self.plot.draw()
                self.assertEqual(self.spans(), spans)
                for before, after in zip(point, self.plot.data_at_pixel(self.x, self.y)):
                    self.assertAlmostEqual(before, after)
                self.wheel(state, -120)
                self.plot.draw()
                self.assertEqual(self.spans(), (200., 100.))
        self.assertEqual(tuple(self.plot.series), original)

    def test_ticks_override_modifiers_and_margins_ignore_wheel(self):
        left, top, right, bottom = self.plot._plot_rect
        self.wheel(x=left - 20, y=bottom + 15)
        self.wheel(y=top - 5)
        self.wheel(x=right + 5)
        self.assertIsNone(self.plot._interaction_draw_after_id)
        self.wheel(SHIFT, y=bottom + 12)
        self.assertEqual(self.spans(), (160., 100.))
        self.wheel(CTRL, x=left - 18)
        self.assertEqual(self.spans(), (160., 80.))
        self.wheel(delta=-120, y=bottom + 12)
        self.assertEqual(self.spans(), (200., 80.))
        self.wheel(delta=-120, x=left - 18)
        self.assertEqual(self.spans(), (200., 100.))

    def test_switch_modifiers_during_one_burst_preserves_the_other_axis(self):
        self.wheel()
        y_bounds = self.plot.current_y_bounds()
        self.wheel(CTRL)
        self.assertEqual(self.plot.current_y_bounds(), y_bounds)
        self.assertEqual(self.spans(), (128., 80.))
        x_bounds = self.plot.current_x_bounds()
        self.wheel(SHIFT)
        self.assertEqual(self.plot.current_x_bounds(), x_bounds)
        self.assertEqual(self.spans(), (128., 64.))
        self.wheel(delta=-120)
        self.plot.draw()
        self.assertEqual(self.spans(), (160., 80.))

    def test_burst_uses_pending_ranges_and_one_redraw(self):
        point = self.plot.data_at_pixel(self.x, self.y)
        with mock.patch.object(self.canvas, "after", wraps=self.canvas.after) as timer:
            for _ in range(5):
                self.wheel()
            self.assertEqual(timer.call_count, 1)
            self.assertEqual(timer.call_args[0][0], 16)
        self.assertEqual(self.spans(), (65.536, 32.768))
        self.plot.draw()
        self.assertIsNone(self.plot._interaction_draw_after_id)
        for before, after in zip(point, self.plot.data_at_pixel(self.x, self.y)):
            self.assertAlmostEqual(before, after)

    def test_ctrl_wheel_keeps_auto_y_scale_even_when_tall_peak_leaves_view(self):
        self.plot.set_data(list(range(101)), [1000.] + [2.] * 100, "历史光谱")
        self.plot.reset_y()
        original_y = self.plot.current_y_bounds()
        for _ in range(4):
            self.wheel(CTRL)
        self.plot.draw()
        self.assertGreater(self.plot.current_x_bounds()[0], 2.)
        self.assertEqual(self.plot.current_y_bounds(), original_y)
        self.plot.reset_view()
        self.assertIsNone(self.plot.y_min)

    def test_repeated_zoom_out_stops_at_full_counts_without_extra_draws(self):
        p = self.plot
        p.set_data([194., 400., 989.], [10., 42000., 12.], "强度 (counts)",
                   preferred_y_bounds=(0., 63050.))
        for state, x in ((SHIFT, self.x), (0, self.x), (0, 5)):
            with self.subTest(state=state, x=x):
                for _ in range(5):
                    self.wheel(state, x=x)
                self.assertLess(self.spans()[1], 63050.)
                for _ in range(120):
                    self.wheel(state, -120, x=x)
                p.draw()
                self.assertEqual(p.current_y_bounds(), (0., 63050.))
                self.assertEqual(p.current_x_bounds(), (194., 989.))
                self.wheel(state, -120, x=x)
                self.assertIsNone(p._interaction_draw_after_id)

    def test_default_zoom_out_stops_each_axis_independently(self):
        for state in (CTRL, SHIFT):
            with self.subTest(state=state):
                self.wheel(state)
                self.wheel(state)
                self.wheel(delta=-120)
                self.assertEqual(self.spans(), (160., 100.) if state == CTRL else (200., 80.))
                self.wheel(delta=-120)
                self.assertEqual(self.spans(), (200., 100.))

    def test_oversized_y_range_recovers_on_next_zoom_out_without_changing_x(self):
        p = self.plot
        p.limit_callback = mock.Mock()
        p.x_min, p.x_max = 420., 510.
        p.y_min, p.y_max = -1.4e7, 3.7e7
        p.draw()
        self.wheel(SHIFT, -120)
        self.assertEqual(p.current_y_bounds(), (0., 100.))
        self.assertEqual(p.current_x_bounds(), (420., 510.))
        p.limit_callback.assert_not_called()
        self.wheel(SHIFT, -120)
        p.limit_callback.assert_called_once_with()

    def test_auto_limits_match_reset_for_all_visible_spectra_and_follow_changes(self):
        p = self.plot
        for peak, baseline in ((150., 10.), (-80., -5.), (-2., 4.), (1., 1.)):
            with self.subTest(peak=peak, baseline=baseline):
                xs = tuple(range(101))
                p.set_series([
                    PlotSeries("主线", xs, (baseline,) * 101, "#123456"),
                    PlotSeries("参考", xs, (peak, float("nan")) + (baseline,) * 99, "#119911"),
                    PlotSeries("隐藏", xs, (1e9,) * 101, "#333333", visible=False),
                ], "历史光谱")
                p.reset_view()
                full = p.current_y_bounds()
                self.assertLessEqual(full[0], min(0., peak, baseline))
                self.assertGreaterEqual(full[1], max(0., peak, baseline))
                self.assertLess(full[1], 1000.)
                for _ in range(4):
                    self.wheel(CTRL)
                p.draw()
                self.assertGreater(p.current_x_bounds()[0], 2.)
                p.reset_y()
                for _ in range(30):
                    self.wheel(SHIFT, -120)
                self.assertEqual(p.current_y_bounds(), full)
                p.reset_view()
                self.assertFalse(p.zoom_both(1.35, 50., sum(full) / 2))
                self.assertEqual(p.current_y_bounds(), full)

    def test_zoom_limits_keep_out_of_nominal_range_data(self):
        p = self.plot
        for label, nominal, data in (("透过率 (%)", (0., 100.), (20., 130.)),
                                     ("吸光度 (A)", (0., 3.), (-1., 5.))):
            with self.subTest(label=label):
                p.set_data([400., 600.], list(data), label, preferred_y_bounds=nominal)
                p.reset_view()
                full = p.current_y_bounds()
                self.assertLessEqual(full[0], min(data))
                self.assertGreater(full[1], max(data))
                self.wheel(SHIFT)
                for _ in range(10):
                    self.wheel(SHIFT, -120)
                self.assertEqual(p.current_y_bounds(), full)

    def test_middle_and_hand_pan_stop_at_both_edges_without_changing_scale(self):
        p = self.plot
        for button in (1, 2):
            with self.subTest(button=button):
                p.set_interaction_mode("drag" if button == 1 else "normal")
                p.reset_view()
                for zoomed in (False, True):
                    if zoomed:
                        self.wheel()
                        p.draw()
                    start = self.spans()
                    # Separate the two drag gestures from the double-click reset.
                    self.canvas.event_generate(f"<ButtonPress-{button}>", x=self.x, y=self.y,
                                               time=2000 if zoomed else 1000)
                    self.assertIsNotNone(p._pan_origin)
                    for distance in (2000, -2000):
                        self.canvas.event_generate("<Motion>", x=self.x + distance, y=self.y + distance,
                                                   state=0x100 if button == 1 else 0x200)
                        self.assertEqual(self.spans(), start)
                        if distance > 0:
                            self.assertEqual(p.current_x_bounds()[0], 400.)
                            self.assertEqual(p.current_y_bounds()[1], 100.)
                        else:
                            self.assertEqual(p.current_x_bounds()[1], 600.)
                            self.assertEqual(p.current_y_bounds()[0], 0.)
                    self.canvas.event_generate(f"<ButtonRelease-{button}>", x=self.x, y=self.y)

    def test_middle_pan_restores_previous_tool_and_matches_hand_drag(self):
        p = self.plot
        self.wheel()
        p.draw()
        p.set_interaction_mode("crosshair")
        p.crosshair_position = (500., 50.)
        start = (*p.current_x_bounds(), *p.current_y_bounds())
        self.canvas.event_generate("<ButtonPress-2>", x=self.x, y=self.y)
        self.assertEqual(self.canvas.cget("cursor"), "fleur")
        self.canvas.event_generate("<Motion>", x=self.x + 20, y=self.y + 18, state=0x200)
        self.canvas.event_generate("<ButtonRelease-2>", x=self.x + 20, y=self.y + 18)
        result = (*p.current_x_bounds(), *p.current_y_bounds())
        self.assertLess(result[0], start[0])
        self.assertGreater(result[2], start[2])
        self.assertEqual(self.spans(), (160., 80.))
        self.assertEqual(p.interaction_mode, "crosshair")
        self.assertEqual(self.canvas.cget("cursor"), "crosshair")
        self.assertEqual(p.crosshair_position, (500., 50.))
        self.assertIsNone(p.cursor_index)
        p.x_min, p.x_max, p.y_min, p.y_max = start
        p.set_interaction_mode("drag")
        p.draw()
        p.on_press(SimpleNamespace(x=self.x, y=self.y))
        end = SimpleNamespace(x=self.x + 20, y=self.y + 18)
        p.on_drag(end)
        p.on_release(end)
        self.assertEqual((*p.current_x_bounds(), *p.current_y_bounds()), result)

    def test_blank_double_click_restores_range_and_prior_cursor(self):
        self.plot.set_cursor_index(2)
        self.wheel()
        self.plot.draw()
        self.double_click(self.x, self.y)
        self.assertEqual(self.spans(), (200., 100.))
        self.assertEqual(self.plot.cursor_index, 2)
        self.assertIsNone(self.plot._interaction_draw_after_id)

    def test_double_click_on_curve_or_inline_legend_does_not_reset(self):
        p = self.plot
        p.set_series([PlotSeries("样品", (400., 600.), (50., 50.), "#2255bb")], "强度",
                     preferred_y_bounds=(0., 100.))
        self.wheel(CTRL)
        p.draw()
        left, top, right, bottom = p._plot_rect
        self.double_click((left + right) / 2, (top + bottom) / 2)
        self.assertEqual(self.spans(), (160., 100.))
        x, y, _, _ = p._legend_rects[0]
        self.wheel(x=x + 5, y=y + 5)
        self.double_click(x + 5, y + 5)
        self.assertEqual(self.spans(), (160., 100.))

    def test_repeated_zoom_keeps_finite_bounds_and_distinct_y_ticks(self):
        for _ in range(180):
            self.wheel()
        self.plot.draw()
        lo, hi = self.plot.current_y_bounds()
        self.assertTrue(math.isfinite(lo) and math.isfinite(hi) and lo < hi)
        self.assertGreaterEqual(self.spans()[0], .2)
        labels = [self.canvas.itemcget(i, "text") for i in self.canvas.find_withtag("y_tick_label")]
        self.assertGreater(len(labels), 1)
        self.assertEqual(len(labels), len(set(labels)))

    def test_default_zoom_preserves_anchor_when_longer_ticks_move_left_margin(self):
        point = self.plot.data_at_pixel(self.x, self.y)
        self.wheel()
        self.plot.PLOT_LEFT += 15
        self.plot.draw()
        for before, after in zip(point, self.plot.data_at_pixel(self.x, self.y)):
            self.assertAlmostEqual(before, after)

    def test_empty_view_ignores_navigation(self):
        p = self.plot
        p.set_series([], "强度")
        self.wheel()
        self.canvas.event_generate("<ButtonPress-2>", x=self.x, y=self.y)
        self.assertIsNone(p._pan_origin)
        self.canvas.event_generate("<ButtonRelease-2>", x=self.x, y=self.y)
        self.double_click(self.x, self.y)
        self.assertIsNone(p._interaction_draw_after_id)
        self.assertIsNone(p.current_x_bounds())
