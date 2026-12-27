# -*- coding: utf-8 -*-
"""v38 : vraie mise a jour avec le vrai traqueur.exe (python tests/maj_reelle_v38.py dist/traqueur.exe). Faux site sur 127.0.0.1, dossiers personnels
remplaces, dossier avec accent. Reussi si le NOUVEL exe, une fois en place, redemande sa version au site."""
import hashlib, json, os, subprocess, sys, tempfile, threading, time  # noqa: E401
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # console de GitHub en cp1252
vieux = open(sys.argv[1], "rb").read(); neuf = vieux + b"\0" * 16; vus = []


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        vus.append(self.path); p = self.path.split("?")[0]
        b = neuf if p.endswith(".exe") else json.dumps(dict(version=9999 if sum("traqueur_maj" in v for v in vus) == 1 else 1, taille=len(neuf), sha256=hashlib.sha256(neuf).hexdigest(), fichier="dist/traqueur.exe")).encode() if p == "/traqueur_maj.json" else b"{}"
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    do_POST = do_GET

    def log_message(self, *a):
        pass


site = ThreadingHTTPServer(("127.0.0.1", 0), Site); threading.Thread(target=site.serve_forever, daemon=True).start()
d = tempfile.mkdtemp(prefix="acm é maj "); exe = os.path.join(d, "traqueur.exe"); open(exe, "wb").write(vieux)
env = dict(os.environ, ACM_TRAQUEUR_URL_TEST="http://127.0.0.1:%d" % site.server_port, LOCALAPPDATA=d, APPDATA=d, PYTHONIOENCODING="utf-8")
p = subprocess.Popen([exe], cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=open(os.path.join(d, "sortie.txt"), "wb"), stderr=subprocess.STDOUT)
ok = False
for _ in range(120):
    time.sleep(.5)
    if sum("traqueur_maj" in v for v in vus) >= 2:
        ok = True; break
en_place = os.path.getsize(exe) == len(neuf)
time.sleep(3); print(open(os.path.join(d, "sortie.txt"), encoding="utf-8", errors="replace").read()[-900:]); print("demandes :", vus[:8], "| nouvel exe en place :", en_place, "| ancien ferme :", p.poll() is not None)
subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Process traqueur* -EA SilentlyContinue | ? { $_.Path -like '%s*' } | Stop-Process -Force" % d.replace("'", "''")])
print("MISE A JOUR REELLE :", "OK" if ok and en_place else "ECHEC"); sys.exit(0 if ok and en_place else 1)
