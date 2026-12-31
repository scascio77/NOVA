"""NOVA core window: dataset manager, preprocessing, visualisation, export. Techniques and features plug in around it."""
from nova.common import *
from nova.dataset import Dataset
from nova.fileio import read_any, read_peaks
from nova.processing import process, pick_peaks
from nova.registry import REGISTRY, discover
from nova.features.background import BackgroundMixin
from nova.features.peaks import PeakMixin, fmt_hkl
from nova.features.smoothing import SmoothingMixin
from nova.features.timeaxis import TimeMixin, TIME_MODES, STYLES_3D

ALWAYS = {"data", "datasets", "props", "preproc", "viz", "axes", "export"}


class Core:
    SECTIONS = {
        "data": (10, "Data", "build_data"),
        "datasets": (20, "Dataset Manager (double-click = show/hide)", "build_datasets"),
        "props": (30, "Dataset Properties", "build_props"),
        "preproc": (40, "Preprocessing", "build_preproc"),
        "viz": (110, "Visualization", "build_viz"),
        "axes": (115, "Axes", "build_axes"),
        "export": (120, "Export", "build_export"),
    }

    def __init__(self, root):
        self.root, self.ds, self._job, self._loading = root, [], None, False
        self.curves, self.main_ax, self._view, self._fit_ctx = [], None, None, None
        self._pv = None  # last preview size (so the preview is only re-fitted when it changes)
        root.title("NOVA - Numerical Omnitechnique Visualization and Analysis")
        root.geometry("1380x860")
        self.vars = {}
        self.active, self.sections = set(), {}
        self._style()
        self._build()
        self.tech_changed()

    def _style(self):
        s = ttk.Style(); s.theme_use("clam")
        s.configure(".", background=BG, foreground=INK, font=(FONT, 11))
        s.configure("TFrame", background=BG)
        s.configure("TLabel", background=BG, foreground=MUTED)
        s.configure("TLabelframe", background=BG, bordercolor=LINE, relief="solid", borderwidth=1)
        s.configure("TLabelframe.Label", background=BG, foreground=NAVY, font=(FONT, 11, "bold"))
        s.configure("TButton", background="#e6eaf2", foreground=INK, borderwidth=0, padding=(10, 6), focuscolor="#e6eaf2")
        s.map("TButton", background=[("active", "#d5dcea"), ("pressed", "#c6cfe2")])
        s.configure("Accent.TButton", background=ACCENT, foreground="white", font=(FONT, 11, "bold"), focuscolor=ACCENT)
        s.map("Accent.TButton", background=[("active", "#1f5bd6"), ("pressed", "#1a4fbd")])
        s.configure("TEntry", fieldbackground="white", bordercolor=LINE, lightcolor=LINE, darkcolor=LINE, padding=4)
        s.configure("TCombobox", fieldbackground="white", background="white", bordercolor=LINE,
                    lightcolor=LINE, darkcolor=LINE, arrowcolor=NAVY, padding=4)
        s.map("TCombobox", fieldbackground=[("readonly", "white")], foreground=[("readonly", INK)],
              selectbackground=[("readonly", "white")], selectforeground=[("readonly", INK)])
        s.configure("TCheckbutton", background=BG, foreground=INK)
        s.map("TCheckbutton", background=[("active", BG)])
        s.configure("Treeview", background="white", fieldbackground="white", rowheight=24, borderwidth=0)
        s.map("Treeview", background=[("selected", "#dbe6fd")], foreground=[("selected", NAVY)])
        s.configure("Treeview.Heading", background="#e6eaf2", foreground=NAVY, relief="flat", font=(FONT, 9, "bold"))
        s.configure("Vertical.TScrollbar", background="#cfd6e4", troughcolor=BG, borderwidth=0, arrowsize=12)
        self.root.configure(bg=BG)

    def V(self, name, kind, val):
        v = {"s": tk.StringVar, "b": tk.BooleanVar}[kind](value=val)
        v.trace_add("write", self.sched)
        self.vars[name] = v
        return v

    def sched(self, *_):
        if self._loading:
            return
        if self._job:
            self.root.after_cancel(self._job)
        self._job = self.root.after(150, self.draw)

    def status(self, msg, err=False):
        self.lbl.config(text=msg, fg="#b00020" if err else INK)

    def row(self, parent, text, widget_fn):
        f = ttk.Frame(parent); f.pack(fill="x", pady=2)
        ttk.Label(f, text=text, width=15).pack(side="left")
        w = widget_fn(f); w.pack(side="left", fill="x", expand=True)
        return w

    def entry(self, p, text, name, val, cmd=None):
        v = cmd or self.V(name, "s", val)
        return self.row(p, text, lambda f: ttk.Entry(f, textvariable=v, width=10))

    def combo(self, p, text, name, vals, val):
        v = self.V(name, "s", val)
        return self.row(p, text, lambda f: ttk.Combobox(f, textvariable=v, values=vals, state="readonly", width=18))

    def check(self, p, text, name, val=False):
        ttk.Checkbutton(p, text=text, variable=self.V(name, "b", val)).pack(anchor="w")

    def load(self, ref=False):
        ft = [("Supported data", "*.csv *.txt *.dat *.xy *.tsv *.asc *.jdx *.dx *.jdf *.xlsx *.xls"), ("All files", "*.*")
        ]
        if ref:
            ft = [("Reference phases", "*.cif *.txt *.xy *.csv *.dat *.xlsx"), ("All files", "*.*")]
        paths = filedialog.askopenfilenames(title="Select reference files (.cif / .txt / .xy)" if ref else "Select data files", filetypes=ft)
        for path in paths:
            if ref and Path(path).suffix.lower() == ".cif":
                self._add_cif(path)
                continue
            if ref:  # peak list: column 1 = 2theta, column 2 = intensity
                try:
                    px, py = read_peaks(path)
                except Exception as e:
                    messagebox.showerror("Reference error", f"{Path(path).name}:\n{e}")
                    continue
                d = self._add(px, py, Path(path).stem, self.ref_color(), "ref")
                if d:
                    self.status(f"Added reference '{d.label}': {len(px)} peak(s).")
                continue
            try:
                x, Y, names = read_any(path)
            except Exception as e:
                messagebox.showerror("Load error", f"{Path(path).name}:\n{e}")
                continue
            stem, k = Path(path).stem, Y.shape[1]
            col = lambda: PALETTE[len([d for d in self.ds if d.kind == "data"]) % len(PALETTE)]
            if self.vars["tech"].get() == "XY" and self.vars["errcol"].get() and k >= 2:
                for j in range(0, k - 1, 2):
                    self._add(x, Y[:, j], names[j] or stem, col(), yerr=Y[:, j + 1])
            else:
                for j in range(k):
                    self._add(x, Y[:, j], (names[j] or stem) if k > 1 else stem, col())
        self.refresh()
        self.sched()

    def _add(self, x, y, label, color, kind="data", yerr=None):
        m = np.isfinite(y) & (np.isfinite(yerr) if yerr is not None else True)
        if m.sum() < (1 if kind == "ref" else 3):  # a reference may be a single peak
            return None
        names, lab, n = {d.label for d in self.ds}, label, 2
        while lab in names:
            lab, n = f"{label} ({n})", n + 1
        d = Dataset(x[m], y[m], lab, color, kind, None if yerr is None else yerr[m])
        self.ds.append(d)
        return d

    def refresh(self, keep=None):
        self.tree.delete(*self.tree.get_children())
        for i, d in enumerate(self.ds):
            role = "ref" if d.kind == "ref" else ("blank" if d.is_blank else "sample")
            self.tree.insert("", "end", iid=str(i), values=("☑" if d.visible else "☐", d.label, role))
        self.blank_cb["values"] = ["(none)"] + [d.label for d in self.ds if d.kind == "data"]
        if keep is not None and keep < len(self.ds):
            self.tree.selection_set(str(keep))

    def cur(self):
        s = self.tree.selection()
        return (int(s[0]), self.ds[int(s[0])]) if s else (None, None)

    def on_select(self, _=None):
        i, d = self.cur()
        if d is None:
            return
        self._loading = True
        self.sel["label"].set(d.label); self.sel["xshift"].set(str(d.xshift)); self.sel["yscale"].set(str(d.yscale)); self.sel["yoffset"].set(f"{d.yoffset:g}"); self.sel["lstyle"].set(d.lstyle)
        self.sel["lwidth"].set("" if d.lwidth is None else f"{d.lwidth:g}")
        self.sel["bscale"].set(str(d.bscale)); self.sel["blank"].set(d.blank.label if d.blank else "(none)")
        self.sel_isblank.set(d.is_blank)
        self.sel["time"].set("" if d.t is None else f"{d.t / UNIT[self.vars['tunit'].get()]:g}")
        self._loading = False

    def sel_changed(self, *_):
        if self._loading:
            return
        i, d = self.cur()
        if d is None:
            return
        f = lambda s, dflt: (float(s) if re.match(r"^\s*[-+]?\d*\.?\d+([eE][-+]?\d+)?\s*$", s) else dflt)
        d.label = self.sel["label"].get() or d.label
        d.xshift, d.yscale = f(self.sel["xshift"].get(), d.xshift), f(self.sel["yscale"].get(), d.yscale)
        d.bscale, d.is_blank = f(self.sel["bscale"].get(), d.bscale), self.sel_isblank.get()
        d.yoffset = f(self.sel["yoffset"].get(), d.yoffset)
        ls = self.sel["lstyle"].get()
        d.lstyle = ls if ls in LINESTYLES else d.lstyle
        tw = self.sel["lwidth"].get().strip()
        d.lwidth = None if tw == "" else f(tw, d.lwidth)
        tt = self.sel["time"].get().strip()
        if tt == "":
            d.t = None
        elif re.match(r"^[-+]?\d*\.?\d+([eE][-+]?\d+)?$", tt):
            d.t = float(tt) * UNIT[self.vars["tunit"].get()]
        name = self.sel["blank"].get()
        d.blank = next((o for o in self.ds if o.label == name and o is not d and o.kind == "data"), None)
        self._loading = True
        self.refresh(i)
        self._loading = False
        self.sched()

    def blank_all(self):
        i, d = self.cur()
        if d is None or d.kind != "data":
            return self.status("Select a dataset to use as the blank.", True)
        d.is_blank = True
        for o in self.ds:
            if o.kind == "data" and not o.is_blank:
                o.blank = d
        self.refresh(i); self.on_select(); self.sched()

    def toggle_vis(self, e):
        iid = self.tree.identify_row(e.y)
        if iid:
            self.ds[int(iid)].visible ^= True
            self.refresh(int(iid)); self.sched()

    def move(self, dlt):
        i, d = self.cur()
        if d is None or not 0 <= i + dlt < len(self.ds):
            return
        self.ds[i], self.ds[i + dlt] = self.ds[i + dlt], self.ds[i]
        self.refresh(i + dlt); self.sched()

    def pick_color(self):
        i, d = self.cur()
        if d is None:
            return
        c = colorchooser.askcolor(color=d.color)[1]
        if c:
            d.color = c; self.vars["cmap"].set("Custom colors"); self.sched()

    def remove(self):
        i, d = self.cur()
        if d is None:
            return
        for o in self.ds:
            if o.blank is d: o.blank = None
        self.ds.pop(i); self.refresh(); self.sched()

    def clear(self):
        self.ds.clear(); self.refresh(); self.sched()

    def _build(self):
        head = tk.Frame(self.root, bg=NAVY)
        head.pack(side="top", fill="x")
        tk.Label(head, text="NOVA", font=(FONT, 24, "bold"), fg="white", bg=NAVY).pack(side="left", padx=(20, 14), pady=10)
        tk.Frame(head, width=1, bg="#3a4f73").pack(side="left", fill="y", pady=14)
        tk.Label(head, text="Numerical Omnitechnique Visualization and Analysis",
                 font=(FONT, 12), fg="#aebfdc", bg=NAVY).pack(side="left", padx=14)
        tk.Frame(self.root, height=3, bg=ACCENT).pack(side="top", fill="x")
        left = ttk.Frame(self.root); left.pack(side="left", fill="y")
        cv = tk.Canvas(left, width=345, highlightthickness=0, bg=BG)
        sb = ttk.Scrollbar(left, command=cv.yview)
        cv.configure(yscrollcommand=sb.set); sb.pack(side="right", fill="y"); cv.pack(side="left", fill="y")
        p = ttk.Frame(cv); cv.create_window((0, 0), window=p, anchor="nw")
        p.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        div = 1 if sys.platform == "darwin" else 120
        cv.bind_all("<MouseWheel>", lambda e: cv.yview_scroll(int(-e.delta / div) or (-1 if e.delta > 0 else 1), "units")
                    if str(e.widget).startswith(str(left)) else None)
        for klass in type(self).__mro__:  # sections come from the core and every mixed-in feature / technique
            for sid, (order, title, fn) in klass.__dict__.get("SECTIONS", {}).items():
                fr = ttk.LabelFrame(p, text=title, padding=5)
                self.sections[sid] = (order, title, fr)
                getattr(self, fn)(fr)
        right = ttk.Frame(self.root); right.pack(side="left", fill="both", expand=True)
        self.fig = Figure(figsize=(7, 5), dpi=100, facecolor="white")
        self.stage = tk.Frame(right, bg="#dfe5ee")  # grey surround: the white page inside is the figure at export size
        self.cv = FigureCanvasTkAgg(self.fig, master=self.stage)
        self.toolbar = NavigationToolbar2Tk(self.cv, right)
        self.toolbar.pack(side="top", fill="x")
        self.cv.mpl_connect("button_press_event", self.on_click)
        self.cv.mpl_connect("resize_event", self.on_resize)
        self.cv.mpl_connect("scroll_event", self.on_scroll)
        self.stage.pack(fill="both", expand=True)
        self.stage.bind("<Configure>", self.fit_preview)
        self.lbl = tk.Label(right, text="Choose a technique and load data.", anchor="w", bg="white", padx=10, pady=5, font=(FONT, 11))
        self.lbl.pack(fill="x")

    def tech_changed(self):
        t = REGISTRY[self.vars["tech"].get()]
        self._loading = True
        preset = {"xlabel": t.xlabel, "ylabel": t.ylabel, "reverse": t.reverse, "norm": t.norm,
                  "bgdown": False, "minima": False, "hklfmt": False, "show_x": True, "show_y": True,
                  "axlo": "", "axhi": "", "aylo": "", "ayhi": "", "xstep": "", "ystep": "", **t.defaults}
        for k, v in preset.items():
            if k in self.vars:
                self.vars[k].set(v)
        self.mode_cb["values"] = list(t.modes)
        if self.vars["mode"].get() not in t.modes:
            self.vars["mode"].set("Overlay")
        self._loading = False
        self.apply_sections(ALWAYS | set(t.sections))
        self.sched()
        self.status(t.hint)

    def on(self, sid):
        return sid in self.active

    def apply_sections(self, active):
        """Show only the side-panel sections that belong to the selected technique ."""
        self.active = set(active)
        for _o, _t, fr in self.sections.values():
            fr.pack_forget()
        for sid, (_o, title, fr) in sorted(self.sections.items(), key=lambda kv: kv[1][0]):
            if sid in self.active:
                fr.configure(text=title)
                fr.pack(fill="x", padx=4, pady=2)

    def name_labels(self, ax, G, colors):
        """Write each trace's name right next to the trace (instead of a legend), in the trace's colour."""
        x0, x1 = ax.get_xlim()  # left and right edge as displayed (also correct on a reversed axis)
        pos = G["namepos"]
        edge = x0 if pos == "Inside left" else x1
        span = abs(x1 - x0)
        for i, (d, x, y0, yp) in enumerate(self.curves):
            m = np.abs(x - edge) <= .02 * span
            ye = float(yp[m].mean()) if m.any() else float(np.interp(edge, x, yp))
            outside = pos == "Outside right"
            t = ax.annotate(d.label, (edge, ye), xytext=(6, 0) if outside else (-4 if edge == x1 else 4, 5),
                            textcoords="offset points", ha="left" if outside or edge == x0 else "right",
                            va="center" if outside else "bottom", color=colors[i],
                            fontsize=G["legsize"] or G["font"], annotation_clip=False)
            t._nova_name = True  # not a peak label: the peak-label fitting must ignore it

    def _keep_left_visible(self, f):
        """tight_layout can miss the Y label (reference panels, colorbars, long labels): widen the left margin if clipped."""
        try:
            r = f.canvas.get_renderer()
            for _ in range(3):
                x0 = f.get_tightbbox(r).x0  # inches; < 0 means something sticks out past the left edge
                if x0 >= 0.03:
                    break
                f.subplots_adjust(left=min(f.subplotpars.left + (0.03 - x0) / f.get_figwidth() + .004, .5))
            for _ in range(3):  # ...and the right edge (trace names written outside the plot)
                over = f.get_tightbbox(r).x1 - (f.get_figwidth() - 0.03)
                if over <= 0:
                    break
                f.subplots_adjust(right=max(f.subplotpars.right - over / f.get_figwidth() - .004, .5))
        except Exception:
            pass

    def _relayout(self, f, ax, G, base, zoomed):
        """Lay the figure out, then grow the plot box so every peak label fits inside it."""
        f.tight_layout()
        self._keep_left_visible(f)
        if zoomed:
            return
        ax.set_xlim(*base[0]); ax.set_ylim(*base[1])  # restart from the limits without label headroom
        self._fit_labels(f, ax, G)
        f.tight_layout()
        self._keep_left_visible(f)
        self._fit_labels(f, ax, G)

    def _refit(self):
        c = self._fit_ctx
        if c and c[0] is self.main_ax:
            try:
                self._relayout(self.fig, *c)
            except Exception:
                pass

    def fit_preview(self, _ev=None, redraw=True):
        """Show the figure at the export size and shape (Export: width x height), scaled to fit the window,
        so what you see is what is saved: same proportions, same label sizes relative to the plot."""
        try:
            fw, fh = float(self.vars["fw"].get()), float(self.vars["fh"].get())
            W, H = self.stage.winfo_width() - 24, self.stage.winfo_height() - 24
            if fw <= 0 or fh <= 0 or W < 60 or H < 60:
                return
            dpi = min(W / fw, H / fh)
            key = (round(fw, 3), round(fh, 3), int(W), int(H))
            if key == self._pv:
                return
            self._pv = key
            self.fig.set_dpi(dpi)
            self.fig.set_size_inches(fw, fh, forward=False)
            self.cv.get_tk_widget().place(relx=.5, rely=.5, anchor="center", width=int(fw * dpi), height=int(fh * dpi))
            if redraw:
                self.sched()
        except Exception:
            pass

    def on_resize(self, ev):  # the window / figure size changed: label sizes in pixels changed too
        self._refit()

    def _fit_labels(self, f, ax, G):
        """Grow the plot box until every peak label sits inside it. Limits you typed under Axes are respected."""
        from matplotlib.text import Annotation
        try:
            r = f.canvas.get_renderer()
            for _ in range(8):
                notes = [t for t in ax.texts if isinstance(t, Annotation) and t.get_visible() and not getattr(t, "_nova_name", False)]
                if not notes:
                    return
                ab, bbs = ax.get_window_extent(r), [t.get_window_extent(r) for t in notes]
                pad = 3  # keep a few pixels between the labels and the frame
                top, bot = max(b.y1 for b in bbs) - ab.y1 + pad, ab.y0 - min(b.y0 for b in bbs) + pad
                rgt, lft = max(b.x1 for b in bbs) - ab.x1 + pad, ab.x0 - min(b.x0 for b in bbs) + pad
                if max(top, bot, rgt, lft) <= 0.5:
                    return
                if G["aylo"] is None and G["ayhi"] is None and (top > 0 or bot > 0):
                    y0, y1 = ax.get_ylim(); k = (y1 - y0) / ab.height
                    ax.set_ylim(y0 - (max(bot, 0) * 1.25 + (3 if bot > 0 else 0)) * k,
                                y1 + (max(top, 0) * 1.25 + (3 if top > 0 else 0)) * k)
                if G["axlo"] is None and G["axhi"] is None and (rgt > 0 or lft > 0):
                    a, b = ax.get_xlim(); k = (b - a) / ab.width  # signed, so reversed axes work too
                    ax.set_xlim(a - max(lft, 0) * 1.25 * k, b + max(rgt, 0) * 1.25 * k)
        except Exception:
            pass

    def after_process(self, cur, G):
        """Hook called with the processed traces on every redraw (features can override)."""

    def make_axes(self, f, G):
        return f.add_subplot(111), None

    def decorate_axes(self, f, ax, ctx, G):
        return []

    def build_data(self, b):
        v = self.V("tech", "s", next(iter(REGISTRY)))
        v.trace_add("write", lambda *_: self.tech_changed())
        self.row(b, "Technique", lambda f: ttk.Combobox(f, textvariable=v, values=list(REGISTRY), state="readonly", width=18))
        ttk.Button(b, text="Load data...", style="Accent.TButton", command=self.load).pack(fill="x", pady=2)

    def build_datasets(self, b):
        self.tree = ttk.Treeview(b, columns=("v", "name", "role"), show="headings", height=7, selectmode="browse")
        for c, t, w in (("v", "", 25), ("name", "Name", 190), ("role", "Role", 60)):
            self.tree.heading(c, text=t); self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="x")
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", self.toggle_vis)
        bf = ttk.Frame(b); bf.pack(fill="x", pady=2)
        for t, c in (("↑", lambda: self.move(-1)), ("↓", lambda: self.move(1)), ("Color", self.pick_color),
                     ("Remove", self.remove), ("Clear", self.clear)):
            ttk.Button(bf, text=t, width=7, command=c).pack(side="left")

    def nudge(self, sign):
        """Move the selected trace up or down by the step (% of the tallest trace); 0 resets its offset."""
        i, d = self.cur()
        if d is None or d.kind != "data":
            return self.status("Select a trace in the dataset list first.", True)
        try:
            step = float(self.vars["nudge"].get())
        except ValueError:
            step = 10.0
        d.yoffset = 0.0 if sign == 0 else d.yoffset + sign * step
        self.on_select(); self.sched()

    def vary_styles(self, reset=False):
        """Cycle solid / dashed / dotted ... over the visible traces (or put them all back to solid)."""
        names = list(LINESTYLES)
        k = 0
        for d in self.ds:
            if d.kind == "data" and not d.is_blank:
                d.lstyle = "Solid" if reset else names[k % len(names)]
                k += 1
        self.on_select(); self.sched()

    def reset_offsets(self):
        for d in self.ds:
            d.yoffset = 0.0
        self.on_select(); self.sched()

    def build_props(self, b):
        self.sel = {k: tk.StringVar() for k in ("label", "xshift", "yscale", "yoffset", "bscale", "blank", "time", "lstyle", "lwidth")}
        self.sel_isblank = tk.BooleanVar()
        for k, t in (("label", "Label"), ("xshift", "X shift"), ("yscale", "Y scale"), ("yoffset", "Y offset (% height)"), ("lwidth", "Line width (blank = auto)"), ("bscale", "Background scale"), ("time", "Time (3rd axis)")):
            self.row(b, t, lambda f, k=k: ttk.Entry(f, textvariable=self.sel[k], width=10))
        self.row(b, "Line style", lambda f: ttk.Combobox(f, textvariable=self.sel["lstyle"], values=list(LINESTYLES), state="readonly", width=18))
        sf = ttk.Frame(b); sf.pack(fill="x", pady=2)
        ttk.Button(sf, text="Give each trace a different style", command=self.vary_styles).pack(side="left", expand=True, fill="x")
        ttk.Button(sf, text="All solid", width=8, command=lambda: self.vary_styles(True)).pack(side="left")
        nb = ttk.Frame(b); nb.pack(fill="x", pady=2)  # move the selected trace up / down
        ttk.Button(nb, text="▲ Up", width=7, command=lambda: self.nudge(1)).pack(side="left", expand=True, fill="x")
        ttk.Button(nb, text="▼ Down", width=7, command=lambda: self.nudge(-1)).pack(side="left", expand=True, fill="x")
        ttk.Button(nb, text="Reset", width=6, command=lambda: self.nudge(0)).pack(side="left", expand=True, fill="x")
        self.entry(b, "Nudge step (%)", "nudge", "10")
        ttk.Button(b, text="Reset all offsets", command=self.reset_offsets).pack(fill="x", pady=(0, 4))
        self.blank_cb = self.row(b, "Background spectrum", lambda f: ttk.Combobox(f, textvariable=self.sel["blank"], state="readonly", width=18))
        ttk.Checkbutton(b, text="Is background (hidden unless 'show blanks')", variable=self.sel_isblank).pack(anchor="w")
        for v in list(self.sel.values()) + [self.sel_isblank]:
            v.trace_add("write", self.sel_changed)
        ttk.Button(b, text="Use selected as blank for ALL samples", command=self.blank_all).pack(fill="x")

    def build_preproc(self, b):
        self.combo(b, "Convert", "convert", ["None", "%T → Absorbance", "Absorbance → %T"], "None")
        self.combo(b, "Normalise", "norm", ["None", "Max", "Min-max", "Area"], "None")
        self.check(b, "1st derivative", "deriv")
        self.entry(b, "X min (crop)", "xmin", "")
        self.entry(b, "X max (crop)", "xmax", "")

    def build_viz(self, b):
        self.mode_cb = self.combo(b, "Mode", "mode", ["Overlay", "3D", "Heatmap"], "Overlay")
        self.combo(b, "3D style", "style3d", list(STYLES_3D), "Waterfall (lines)")
        self.combo(b, "Colors", "cmap", ["Custom colors", "viridis", "plasma", "coolwarm", "turbo", "Blues", "magma"], "Custom colors")
        self.entry(b, "Line width", "lw", "1.3")
        self.entry(b, "Font size", "font", "12")
        self.entry(b, "Axis label size", "labsize", "")
        self.entry(b, "Number size", "ticksize", "")
        self.entry(b, "Legend size", "legsize", "")
        self.combo(b, "Trace names", "legstyle", ["Legend box", "Labels next to traces", "None"], "Legend box")
        self.combo(b, "Label position", "namepos", ["Outside right", "Inside right", "Inside left"], "Outside right")
        self.combo(b, "Legend position", "legloc", ["upper right", "upper left", "lower right", "lower left", "best"], "upper right")
        self.entry(b, "X label", "xlabel", ""); self.entry(b, "Y label", "ylabel", "")
        for n, t, d in (("reverse", "Reverse x-axis", False), 
                        ("box", "Full box frame", True),
                        ("show_blanks", "Show blanks", False)):
            self.check(b, t, n, d)

    def range_row(self, p, text, lo, hi, auto):
        f = ttk.Frame(p); f.pack(fill="x", pady=1)
        ttk.Label(f, text=text, width=8).pack(side="left")
        ttk.Entry(f, textvariable=self.V(lo, "s", ""), width=8).pack(side="left", padx=(0, 2))
        ttk.Label(f, text="to", width=2).pack(side="left")
        ttk.Entry(f, textvariable=self.V(hi, "s", ""), width=8).pack(side="left", padx=2)
        ttk.Button(f, text="Auto", width=5, command=auto).pack(side="left", padx=2)

    def button_row(self, p, label, items):
        f = ttk.Frame(p); f.pack(fill="x", pady=1)
        ttk.Label(f, text=label, width=8).pack(side="left")
        for text, cmd in items:
            ttk.Button(f, text=text, width=4, command=cmd).pack(side="left", padx=1)

    def build_axes(self, b):
        self.range_row(b, "X range", "axlo", "axhi", lambda: self.auto_axes("x"))
        self.range_row(b, "Y range", "aylo", "ayhi", lambda: self.auto_axes("y"))
        self.button_row(b, "Zoom X", [("−", lambda: self.zoom("x", 1.25)), ("+", lambda: self.zoom("x", .8)),
                                      ("◀", lambda: self.pan("x", -.2)), ("▶", lambda: self.pan("x", .2))])
        self.button_row(b, "Zoom Y", [("−", lambda: self.zoom("y", 1.25)), ("+", lambda: self.zoom("y", .8)),
                                      ("▼", lambda: self.pan("y", -.2)), ("▲", lambda: self.pan("y", .2))])
        bf = ttk.Frame(b); bf.pack(fill="x", pady=2)
        ttk.Button(bf, text="Auto fit both", command=lambda: self.auto_axes("xy")).pack(side="left", expand=True, fill="x")
        ttk.Button(bf, text="Use current view", command=self.read_view).pack(side="left", expand=True, fill="x")
        ttk.Label(b, text="Scroll over the plot to zoom X (hold Shift for Y). After zooming or panning with the toolbar, "
                          "'Use current view' copies the limits into the boxes. Blank = automatic.", wraplength=300).pack(anchor="w", pady=(0, 4))
        self.check(b, "Show X axis", "show_x", True)
        self.check(b, "Show Y axis", "show_y", True)
        self.check(b, "Left (Y-axis) frame line", "show_left", True)
        self.check(b, "Bottom (X-axis) frame line", "show_bottom", True)
        self.check(b, "Right frame line", "show_right", True)
        self.check(b, "Top frame line", "show_top", True)
        self.check(b, "Minor x ticks", "minor", True)
        self.combo(b, "X tick marks", "xside", ["Bottom", "Top", "Both"], "Bottom")
        self.combo(b, "X tick direction", "xdir", ["Out", "In", "Both"], "Out")
        self.combo(b, "Y tick direction", "ydir", ["Out", "In", "Both"], "Out")
        self.entry(b, "Tick length", "ticklen", "")
        self.combo(b, "Y tick marks", "yside", ["Left", "Right", "Both"], "Left")
        self.combo(b, "Plot bottom", "botmode", ["Tight: baseline (ignore dips)", "Tight: lowest point", "Automatic margin"], "Tight: baseline (ignore dips)")
        self.entry(b, "X tick step", "xstep", ""); self.entry(b, "Y tick step", "ystep", "")
        self.entry(b, "Top headroom (%)", "headtop", ""); self.entry(b, "Bottom headroom (%)", "headbot", "")

    # ---- axis scaling helpers
    def _limits(self):
        ax = self.main_ax
        if ax is None:
            self.status("Plot a spectrum first (3D and heatmap views use the toolbar to zoom).", True)
            return None
        return sorted(ax.get_xlim()), list(ax.get_ylim()), ax.xaxis_inverted()

    def _set_lim(self, axis, lo, hi):
        names = ("axlo", "axhi") if axis == "x" else ("aylo", "ayhi")
        self.vars[names[0]].set(f"{lo:.6g}"); self.vars[names[1]].set(f"{hi:.6g}")

    def zoom(self, axis, factor, center=None):
        """factor < 1 zooms in, > 1 zooms out, about the centre of the view (or the cursor)."""
        lim = self._limits()
        if lim is None:
            return
        lo, hi = lim[0] if axis == "x" else sorted(lim[1])
        c = (lo + hi) / 2 if center is None else center
        self._set_lim(axis, c - (c - lo) * factor, c + (hi - c) * factor)

    def pan(self, axis, frac):
        """Move the view by a fraction of its width; arrows follow what you see (also on a reversed x-axis)."""
        lim = self._limits()
        if lim is None:
            return
        lo, hi = lim[0] if axis == "x" else sorted(lim[1])
        shift = frac * (hi - lo) * (-1 if axis == "x" and lim[2] else 1)
        self._set_lim(axis, lo + shift, hi + shift)

    def auto_axes(self, which):
        for axis, names in (("x", ("axlo", "axhi")), ("y", ("aylo", "ayhi"))):
            if axis in which:
                for n in names:
                    self.vars[n].set("")

    def read_view(self):
        lim = self._limits()
        if lim is not None:
            self._set_lim("x", *lim[0]); self._set_lim("y", *sorted(lim[1]))

    def on_scroll(self, ev):
        if ev.inaxes is None or ev.inaxes is not self.main_ax or ev.xdata is None:
            return
        f = .8 if ev.button == "up" else 1.25
        if ev.key == "shift":
            self.zoom("y", f, ev.ydata)
        else:
            self.zoom("x", f, ev.xdata)

    def build_export(self, b):
        self.entry(b, "DPI", "dpi", "600"); self.entry(b, "Width (in)", "fw", "7"); self.entry(b, "Height (in)", "fh", "5")
        ttk.Label(b, text="The plot window shows the figure at exactly this size and shape.", wraplength=300).pack(anchor="w")
        self.check(b, "Crop whitespace around the figure", "tightsave", False)
        self.check(b, "Transparent background", "transp")
        bf = ttk.Frame(b); bf.pack(fill="x")
        ttk.Button(bf, text="Save figure...", style="Accent.TButton", command=self.save).pack(side="left", expand=True, fill="x")
        ttk.Button(bf, text="Export processed CSV...", command=self.export_csv).pack(side="left", expand=True, fill="x")

    def G(self):
        G = {k: v.get() for k, v in self.vars.items()}
        n = lambda s: float(s) if re.match(r"^\s*[-+]?\d*\.?\d+([eE][-+]?\d+)?\s*$", str(s)) else None
        for k in ("xmin", "xmax", "bgx0", "pkfont", "axlo", "axhi", "aylo", "ayhi", "xstep", "ystep", "labsize", "ticksize", "legsize", "mkfont", "headtop", "headbot", "ticklen"):
            G[k] = n(G[k])
        for k, dflt in (("poly", 3), ("refgap", 0.2), ("refh", 0.8), ("swin", 25), ("spoly", 3), ("lw", 1.3), ("font", 12), ("prom", 5), ("elev", 25), ("azim", -60), ("lam", 1.5406), ("refmin", 1), ("hklmin", 15),
                       ("als_lam", 6), ("als_p", 0.01), ("snip_it", 40), ("markrot", 90), ("mtol", 0.3)):
            G[k] = n(G[k]) if n(G[k]) is not None else dflt
        t = REGISTRY[G["tech"]]  # features of hidden sections are switched off
        if not self.on("baseline"): G["bgmode"] = "None"
        if not self.on("smoothing"): G["smooth_on"] = False
        if not self.on("peaks"): G["peaks"] = False
        if not self.on("time"): G["use_time"] = False
        if not self.on("xyopts"): G["markers"] = False
        if G["mode"] not in t.modes: G["mode"] = "Overlay"
        return G

    def draw(self):
        self._job = None
        self.fit_preview(redraw=False)  # keep the preview at the export size and shape
        f, G = self.fig, self.G()
        f.clear()
        self.curves, self.main_ax, self._fit_ctx = [], None, None
        matplotlib.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "DejaVu Serif"],
                                    "font.size": G["font"], "xtick.direction": "in", "ytick.direction": "in"})
        data = [d for d in self.ds if d.kind == "data" and d.visible and (G["show_blanks"] or not d.is_blank)]
        if not data:
            f.text(.5, .5, "Load data to begin", ha="center", color="grey"); self.cv.draw_idle(); return
        try:
            cur = [(d,) + process(d, G) for d in data]
        except Exception as e:
            self.status(str(e), True); return
        self.after_process(cur, G)
        n, mode = len(cur), G["mode"]
        cm = None if G["cmap"] == "Custom colors" else matplotlib.colormaps[G["cmap"]]
        Ut = UNIT[G["tunit"]]
        havet = bool(G["use_time"]) and all(c[0].t is not None for c in cur)
        tvals = [c[0].t / Ut for c in cur] if havet else list(range(n))
        t_lo, t_hi = min(tvals), max(tvals)
        colors = [d.color if cm is None else cm((tv - t_lo) / ((t_hi - t_lo) or 1)) for tv, (d, *_r) in zip(tvals, cur)]
        dec = REGISTRY[G["tech"]].decimals
        lw = G["lw"]

        if mode in TIME_MODES:
            return self.draw_time(f, G, cur, colors)

        ax, ctx = self.make_axes(f, G)
        self.main_ax = ax
        H = max(np.ptp(y) for _, _, y, _ in cur) or 1  # tallest trace: manual offsets are a % of this
        pk_down = G["pkdir"] == "Down" or (G["pkdir"] == "Auto" and G["minima"])  # auto peak labels
        mk_down = G["pkdir"] == "Down"                                              # manual labels
        ymins, ymaxs, yall = [], [], []
        for i, (d, x, y, e) in enumerate(cur):
            y0 = y
            y = y + d.yoffset / 100 * H  # manual vertical offset (Dataset Properties: Y offset / Up / Down)
            ymins.append(float(np.nanmin(y - e)) if e is not None else float(y.min())); ymaxs.append(float(y.max())); yall.append(y)
            c = colors[i]
            if e is not None or G["markers"]:
                ax.errorbar(x, y, yerr=e, fmt=MARKERS[i % len(MARKERS)], color=c, capsize=4, ms=6,
                            mfc="white", mew=1.3, lw=d.lwidth or lw, ls=LINESTYLES[d.lstyle], label=d.label)
            else:
                ax.plot(x, y, color=c, lw=d.lwidth or lw, ls=LINESTYLES[d.lstyle], label=d.label)
            self.curves.append((d, x, y0, y))
            for mx, txt in (d.marks if self.on("labels") else []):
                if x.min() <= mx <= x.max():
                    ax.annotate(fmt_hkl(txt) if G["hklfmt"] else txt, (mx, float(np.interp(mx, x, y))), xytext=(0, -8 if mk_down else 8), textcoords="offset points",
                                rotation=G["markrot"], ha="center", va="top" if mk_down else "bottom",
                                fontsize=G["mkfont"] or G["pkfont"] or max(G["font"] - 3, 7), color=c,
                                arrowprops=dict(arrowstyle="-", lw=.7, color=c, shrinkA=0, shrinkB=2) if G["leader"] else None)
            if G["peaks"]:
                s = y0
                for k in pick_peaks(s, G["prom"] / 100 * (np.ptp(s) or 1), G["minima"]):
                    ax.annotate(f"{x[k]:.{dec}f}", (x[k], y[k]), xytext=(0, -4 if pk_down else 4),
                                textcoords="offset points", rotation=90, ha="center",
                                va="top" if pk_down else "bottom", fontsize=G["pkfont"] or max(G["font"] - 5, 6), color=c)
        xs = np.concatenate([c[1] for c in cur])
        lo, hi = (G["xmin"] if G["xmin"] is not None else xs.min()), (G["xmax"] if G["xmax"] is not None else xs.max())
        ax.set_xlim((hi, lo) if G["reverse"] else (lo, hi))
        ax.margins(y=.08)
        if G["botmode"].startswith("Tight"):  # the lowest trace sits on the x-axis; offsets between traces are untouched
            if "baseline" in G["botmode"] and not G["deriv"]:  # a few deep dips (spikes, fit artefacts) must not set the floor
                lo_y = min(float(np.nanpercentile(a, 2)) for a in yall)
            else:
                lo_y = min(ymins)
            hi_y = max(ymaxs)
            ax.set_ylim(bottom=lo_y - .015 * ((hi_y - lo_y) or 1))
        if G["minor"]:
            ax.xaxis.set_minor_locator(AutoMinorLocator())
        ax.set_ylabel(G["ylabel"], fontsize=G["labsize"] or G["font"])
        extra = self.decorate_axes(f, ax, ctx, G)
        if G["legstyle"] == "Legend box": ax.legend(frameon=False, loc=G["legloc"], fontsize=G["legsize"] or G["font"])
        if cm is not None and havet and n > 1:
            cb = f.colorbar(ScalarMappable(Normalize(t_lo, t_hi), cm), ax=ax, pad=.02)
            cb.set_label(G["tlabel"] or f"Time ({G['tunit']})", fontsize=G["labsize"] or G["font"])
            cb.ax.tick_params(labelsize=G["ticksize"] or G["font"])
        axes = [ax] + extra
        axes[-1].set_xlabel(G["xlabel"], fontsize=G["labsize"] or G["font"])
        for a in axes:
            a.tick_params(axis="both", which="both", labelsize=G["ticksize"] or G["font"])
        if (G["xstep"] or 0) > 0: ax.xaxis.set_major_locator(MultipleLocator(G["xstep"]))
        if (G["ystep"] or 0) > 0: ax.yaxis.set_major_locator(MultipleLocator(G["ystep"]))
        if G["axlo"] is not None or G["axhi"] is not None:  # user x-range (view only; the data are not cropped)
            xa, xb = sorted(ax.get_xlim())
            lo_, hi_ = (xa if G["axlo"] is None else G["axlo"]), (xb if G["axhi"] is None else G["axhi"])
            ax.set_xlim((hi_, lo_) if G["reverse"] else (lo_, hi_))
        if G["aylo"] is not None or G["ayhi"] is not None:
            ax.set_ylim(bottom=G["aylo"], top=G["ayhi"])
        y0_, y1_ = ax.get_ylim()  # optional extra headroom (% of the Y range) typed under Axes
        if G["headtop"] and G["ayhi"] is None: y1_ += G["headtop"] / 100 * (y1_ - y0_)
        if G["headbot"] and G["aylo"] is None: y0_ -= G["headbot"] / 100 * (y1_ - y0_)
        ax.set_ylim(y0_, y1_)
        zoomed = bool(self._view)
        names_next_to_traces = G["legstyle"] == "Labels next to traces"
        if self._view:  # keep the user's zoom after adding/removing a label
            ax.set_xlim(*self._view[0]); ax.set_ylim(*self._view[1])
            self._view = None
        if names_next_to_traces:
            self.name_labels(ax, G, colors)
        for a in axes:
            for nme, s in a.spines.items():
                s.set_visible(G["box"] or nme in ("left", "bottom"))
            if not G["show_left"]: a.spines["left"].set_visible(False)      # remove the line on the Y-axis side of the frame
            if not G["show_bottom"]: a.spines["bottom"].set_visible(False)
            if not G["show_right"]: a.spines["right"].set_visible(False)   # the right-most border line
            if not G["show_top"]: a.spines["top"].set_visible(False)
        dmap = {"In": "in", "Out": "out", "Both": "inout"}  # Out = marks point away from the plot, toward the numbers
        for a in axes:
            a.tick_params(axis="x", which="both", direction=dmap[G["xdir"]])
        ax.tick_params(axis="y", which="both", direction=dmap[G["ydir"]])
        if G["ticklen"]:
            for a in axes:
                a.tick_params(axis="both", which="major", length=G["ticklen"])
                a.tick_params(axis="both", which="minor", length=G["ticklen"] * .6)
        if G["xside"] in ("Top", "Both"):  # tick marks + numbers above the graph
            ax.tick_params(axis="x", which="both", top=True, labeltop=True)
        if G["xside"] == "Top":  # ...and not below it; the axis label moves up with them
            for a in axes:
                a.tick_params(axis="x", which="both", bottom=False, labelbottom=False)
            axes[-1].set_xlabel("")
            ax.set_xlabel(G["xlabel"], fontsize=G["labsize"] or G["font"])
            ax.xaxis.set_label_position("top")
        if G["yside"] in ("Right", "Both"):  # tick marks + numbers on the right-hand side
            ax.tick_params(axis="y", which="both", right=True, labelright=True)
        if G["yside"] == "Right":
            ax.tick_params(axis="y", which="both", left=False, labelleft=False)
            ax.yaxis.set_label_position("right")
        if not G["show_y"]:  # hide Y tick marks and values; the Y label and axis line stay
            ax.tick_params(axis="y", which="both", left=False, right=False, labelleft=False, labelright=False)
        if not G["show_x"]:  # same for X
            for a in axes:
                a.tick_params(axis="x", which="both", bottom=False, top=False, labelbottom=False, labeltop=False)
        base = (ax.get_xlim(), ax.get_ylim())  # limits before the labels' automatic headroom
        self._relayout(f, ax, G, base, zoomed)
        self._fit_ctx = (ax, G, base, zoomed)
        self.cv.draw_idle()
        self.status(f"{n} trace(s) plotted | {G['tech']} | {mode} | preview = export size {G['fw']} x {G['fh']} in")

    def save(self):
        if not self.ds:
            return self.status("Nothing to save.", True)
        path = filedialog.asksaveasfilename(defaultextension=".pdf", initialfile="nova_figure",
                                            filetypes=[("PDF", "*.pdf"), ("PNG", "*.png"), ("SVG", "*.svg"),
                                                       ("TIFF", "*.tiff"), ("JPEG", "*.jpg")])
        if not path:
            return
        G, old = self.G(), self.fig.get_size_inches().copy()
        try:
            self.fig.set_size_inches(float(G["fw"]), float(G["fh"]))
            self._refit()  # re-fit the labels for the export size
            self.fig.savefig(path, dpi=float(G["dpi"]), bbox_inches="tight" if G["tightsave"] else None, transparent=bool(G["transp"]))
            self.status(f"Saved {path}")
        except Exception as e:
            messagebox.showerror("Save failed", str(e))
        finally:
            self.fig.set_size_inches(old); self._refit(); self.cv.draw_idle()

    def export_csv(self):
        G = self.G()
        data = [d for d in self.ds if d.kind == "data" and d.visible and (G["show_blanks"] or not d.is_blank)]
        if not data:
            return self.status("No visible data to export.", True)
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="nova_processed")
        if not path:
            return
        cols = {}
        for d in data:
            x, y, _ = process(d, G)
            cols[f"{d.label} x"], cols[f"{d.label} y"] = pd.Series(x), pd.Series(y)
        pd.DataFrame(cols).to_csv(path, index=False)
        self.status(f"Exported {path}")


def create_app_class():
    """Discover technique plugins and compose the GUI class from the core, shared features and technique mixins."""
    discover()
    mixins = [t.mixin for t in REGISTRY.values() if t.mixin]
    return type("Nova", tuple(mixins) + (BackgroundMixin, SmoothingMixin, PeakMixin, TimeMixin, Core), {})
