"""Savitzky-Golay smoothing section (adapted from the standalone SmoothingPanel).

Smoothing is applied on the fly inside nova.processing.process(), so the loaded data are never overwritten and
repeated changes never compound - switching it off (or changing the window) always starts from the raw trace.
"""
from nova.common import *


class SmoothingMixin:
    SECTIONS = {"smoothing": (45, "Smoothing (Savitzky-Golay)", "build_smoothing")}
    DEFAULT_WINDOW, DEFAULT_POLY = 25, 3

    def build_smoothing(self, b):
        self.check(b, "Apply smoothing", "smooth_on", False)
        self.smooth_msg = tk.StringVar(value="")
        for text, name, lo, hi, step, default in (("Window (odd, points)", "swin", 3, 999, 2, self.DEFAULT_WINDOW),
                                                  ("Poly order", "spoly", 1, 10, 1, self.DEFAULT_POLY)):
            v = self.V(name, "s", str(default))
            w = self.row(b, text, lambda f, v=v, lo=lo, hi=hi, st=step: ttk.Spinbox(f, from_=lo, to=hi, increment=st, width=6, textvariable=v))
            w.bind("<Return>", self._smooth_fix)
            w.bind("<FocusOut>", self._smooth_fix)
        ttk.Button(b, text="Reset to defaults", command=self._smooth_reset).pack(fill="x", pady=(4, 2))
        ttk.Label(b, textvariable=self.smooth_msg, wraplength=300).pack(anchor="w")

    def _smooth_fix(self, event=None):
        """Clamp to valid values: odd window >= 3, polynomial order 1..window-1 (also when the field is empty or mid-typing)."""
        try:
            w, p = int(float(self.vars["swin"].get())), int(float(self.vars["spoly"].get()))
        except ValueError:
            return
        w = max(3, w) + (max(3, w) % 2 == 0)
        p = max(1, min(p, w - 1))
        self.vars["swin"].set(str(w)); self.vars["spoly"].set(str(p))

    def _smooth_reset(self):
        self.vars["swin"].set(str(self.DEFAULT_WINDOW)); self.vars["spoly"].set(str(self.DEFAULT_POLY))

    def after_process(self, cur, G):
        """Show how wide the window is in x-units, and warn about non-uniform spacing."""
        super().after_process(cur, G)
        if not G["smooth_on"] or not cur:
            self.smooth_msg.set("")
            return
        x = cur[0][1]
        dx = np.abs(np.diff(x[~np.isnan(x)]))
        if dx.size == 0:
            return
        med, w = np.median(dx), int(G["swin"]) + (int(G["swin"]) % 2 == 0)
        msg = f"Window spans \u2248 {w * med:.4g} x-units (spacing \u2248 {med:.4g})."
        if dx.max() > 1.01 * med or dx.min() < 0.99 * med:
            msg += " x spacing is not uniform; consider interpolating first."
        self.smooth_msg.set(msg)
