        if self.path.startswith("/fxtest"):
            import hashlib as _hf3, urllib.parse as _up3
            _kf3 = self.headers.get("X-Batch-Key", "") or ""
            if not BATCH_KEY_SHA or _hf3.sha256(_kf3.encode()).hexdigest() != BATCH_KEY_SHA:
                self.send_response(401); self.end_headers(); self.wfile.write(b'{"error":"unauthorized"}'); return
            _fk = (_up3.parse_qs(_up3.urlparse(self.path).query).get("k") or [""])[0]
            _o4 = {"k": _fk, "in_fx": _fk in FX, "in_univ": _fk in FX_UNIVERSAL}
            try:
                _p4 = asset("x", _fk, 0)
                _o4["path"] = _p4; _o4["bytes"] = os.path.getsize(_p4)
                try: _o4["dur"] = round(_fx_len(_p4), 2)
                except Exception: _o4["dur"] = None
            except Exception as _e4:
                _o4["err"] = str(_e4)[:300]
            _ob4 = json.dumps(_o4, ensure_ascii=False).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(_ob4))); self.end_headers(); self.wfile.write(_ob4); return
        if self.path.startswith("/searchq"):
