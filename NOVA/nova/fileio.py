from nova.common import *


MISSING = {"", "nan", "na", "n/a", "null", "-"}


def read_peaks(path):
    """Reference peak list -> (2theta, intensity).

    Column 1 = 2theta of each reference peak, column 2 = its intensity. Header text, # comments, blank lines and extra
    columns are ignored; a single column of positions gets equal intensities. Any number of peaks (even one) is fine."""
    p = Path(path)
    if p.suffix.lower() in (".xlsx", ".xlsm", ".xls"):
        rows = [[str(v) for v in r if not pd.isna(v)] for r in pd.read_excel(p, header=None).itertuples(index=False)]
    else:
        text = p.read_bytes().decode("utf-8-sig", errors="replace").splitlines()
        rows = [re.split(r"[,;\t ]+", ln.strip()) for ln in text if ln.strip() and not ln.lstrip().startswith("#")]
    xs, ys = [], []
    for r in rows:
        r = [t for t in r if t != ""]
        if r and NUM.match(r[0]):
            xs.append(float(r[0]))
            ys.append(float(r[1]) if len(r) >= 2 and NUM.match(r[1]) else 100.0)
    if not xs:
        raise ValueError("No peaks found. Expected two columns: 2theta, intensity.")
    x, y = np.array(xs), np.clip(np.array(ys), 0, None)
    if not y.any():
        y = np.full_like(y, 100.0)
    o = np.argsort(x)
    return x[o], y[o]


def read_any(path):
    """-> x (n,), Y (n,k), names [k or None].
    Standard layout: column 1 = x (e.g. wavelength), every other column = one sample (header = sample name).
    Tolerates header/junk lines, empty cells (-> NaN) and numeric headers (e.g. times)."""
    p = Path(path)
    if p.suffix.lower() in (".xlsx", ".xlsm", ".xls"):
        rows = [["" if pd.isna(v) else v for v in r] for r in pd.read_excel(p, header=None).itertuples(index=False)]
    else:
        def split(ln):
            ln = ln.rstrip("\r\n")
            if "\t" in ln:
                return [t.strip() for t in ln.split("\t")]
            if "," in ln or ";" in ln:
                return [t.strip() for t in re.split(r"[,;]", ln)]
            return ln.split()
        rows = [split(ln) for ln in p.read_bytes().decode("utf-8-sig", errors="replace").splitlines()]
    ok = lambda t: str(t).strip().lower() in MISSING or NUM.match(str(t).strip())
    isnum = lambda r: len(r) >= 2 and NUM.match(str(r[0]).strip()) and all(ok(t) for t in r[1:])
    data = [r for r in rows if isnum(r)]
    if not data:
        raise ValueError("No numeric data found. Expected: column 1 = x, further columns = samples.")
    lens = [len(r) for r in data]
    k = max(set(lens), key=lens.count)
    first = next(i for i, r in enumerate(rows) if isnum(r) and len(r) == k)
    f = lambda t: float(t) if NUM.match(str(t).strip()) else np.nan
    A = np.array([[f(t) for t in r] for r in data if len(r) == k])
    names = [None] * (k - 1)
    hdr = [str(t).strip() for t in rows[first - 1]] if first > 0 else []
    if len(hdr) == k:
        names = [h or None for h in hdr[1:]]
    if A.shape[0] > 3:  # numeric header row (e.g. 0, 5, 10, 15 min)?
        dx = np.median(np.abs(np.diff(A[1:, 0])))
        if dx > 0 and abs(A[1, 0] - A[0, 0]) > 10 * dx:
            names = [f"{v:g}" if np.isfinite(v) else None for v in A[0, 1:]]
            A = A[1:]
    c0 = A[:, 0]  # a leading point-index column (0..N-1 or 1..N, as some NMR .asc exports have) is not an x-axis
    if A.shape[1] >= 3 and c0[0] in (0, 1) and np.array_equal(c0, c0[0] + np.arange(len(c0))):
        A, names = A[:, 1:], names[1:]
    order = np.argsort(A[:, 0])
    return A[order, 0], A[order, 1:], names


