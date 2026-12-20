import glob, os, runpy
_k = lambda p: int("".join(c for c in os.path.basename(p) if c.isdigit()) or 0)
_f = sorted(glob.glob("bot_v*.py"), key=_k)
runpy.run_path(_f[-1], run_name="__main__") if _f else None
