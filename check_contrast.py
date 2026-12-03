"""WCAG 2.2 contrast check for the SizzleLog palette (1.4.3 text >= 4.5, 1.4.11 UI >= 3)."""
def lum(h):
    h = h.lstrip('#'); r, g, b = [int(h[i:i+2], 16) / 255 for i in (0, 2, 4)]
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
def ratio(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True); return (la + 0.05) / (lb + 0.05)
W='#FFFFFF'; R50='#FDF2F2'; R100='#FADADC'; R700='#A8141C'; R800='#800F16'
checks = [
 ("Body text on white", '#1A1A1A', W, 4.5),
 ("Body text on red-50", '#1A1A1A', R50, 4.5),
 ("Body text on red-100 (warning)", '#1A1A1A', R100, 4.5),
 ("Muted text on white", '#4D4D4D', W, 4.5),
 ("Muted text on red-50", '#4D4D4D', R50, 4.5),
 ("Placeholder on white", '#595959', W, 4.5),
 ("Red text/price on white", R700, W, 4.5),
 ("Red price on red-50 (in cart)", R700, R50, 4.5),
 ("Low-stock text (red-800) on white", R800, W, 4.5),
 ("White on primary button", W, R700, 4.5),
 ("White on button hover", W, R800, 4.5),
 ("White on error alert", W, R700, 4.5),
 ("Secondary button text on white", R700, W, 4.5),
 ("Secondary button text on red-50 hover", R700, R50, 4.5),
 ("Disabled/sold-out text on grey", '#5C5C5C', '#EBEBEB', 4.5),
 ("Sold-out price/name on grey", '#5C5C5C', '#EBEBEB', 4.5),
 ("Status tag white on red", W, R700, 4.5),
 ("Input border vs white (1.4.11)", '#757575', W, 3.0),
 ("Alert left bar red-700 vs white", R700, W, 3.0),
 ("Focus ring vs white (2px white gap separates it from buttons)", '#1A1A1A', W, 3.0),
]
bad = 0
for name, fg, bg, need in checks:
    r = ratio(fg, bg); ok = r >= need; bad += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {r:5.2f}:1  (need {need})  {name}")
# hue check: tints must be pure red (G == B), i.e. no cream/beige cast
for n, h in (("red-50", R50), ("red-100", R100), ("red-300", '#E8A0A4')):
    h2 = h.lstrip('#'); g, b = int(h2[2:4], 16), int(h2[4:6], 16)
    print(f"{'PASS' if abs(g-b) <= 4 else 'FAIL'}  {n} {h}: G={g} B={b} (no yellow cast)")
raise SystemExit(bad)
