# -*- coding: utf-8 -*-
"""Vraie mise a jour 39 -> 40 (python tests/maj_reelle_v40.py ancien.exe nouveau.exe), machine jetable de GitHub seulement.
Cas « simulateur » : la 39 ouverte par un faux simulateur se remplace, puis la 40 sort du simulateur, qui peut se refermer.
Cas « bureau » : la 39 ouverte a la main se remplace et la 40 tourne. Dans les deux cas, le fichier reste la 40 (pas de retour arriere)."""
import hashlib, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time  # noqa: E401

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import acm_sortie as S  # noqa: E402

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("Essai reserve a la machine jetable de GitHub.")
ancien, nouveau = sys.argv[1:3]; data = open(nouveau, "rb").read(); sha = hashlib.sha256(data).hexdigest()
MAJ = json.dumps({"version": 40, "taille": len(data), "sha256": sha, "fichier": "dist/traqueur.exe"}, separators=(",", ":")).encode(); demandes = []


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s):
        p = s.path.split("?")[0]; demandes.append(p)
        b = b"40" if "version.txt" in p else MAJ if "traqueur_maj" in p else data if p.endswith(".exe") else b"{}"
        s.send_response(200); s.send_header("Content-Length", str(len(b))); s.end_headers(); s.wfile.write(b)
    do_POST = do_GET

    def log_message(s, *a): pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()


def nos():
    t = S.table_processus(); return [(n, bool(S.ancetre_sim(pid, t))) for pid, (n, _) in t.items() if n in ("traqueur.exe", "acm_veilleur.exe")]


def tuer(): subprocess.run(["taskkill", "/F", "/IM", "traqueur.exe", "/IM", "acm_veilleur.exe", "/IM", "FlightSimulator2024.exe"], capture_output=True); time.sleep(2)


bilan = True
for cas in ("simulateur", "bureau"):
    demandes.clear(); d = tempfile.mkdtemp(prefix="acm é maj "); exe = os.path.join(d, "traqueur.exe"); shutil.copy(ancien, exe); simu = os.path.join(d, "FlightSimulator2024.exe")
    shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), simu); env = dict(os.environ, PYTHONIOENCODING="utf-8", ACM_TRAQUEUR_URL_TEST="http://127.0.0.1:%d" % srv.server_port)
    trace = os.path.join(d, "trace.txt"); cmd = '"%s" /c "%s"' % (simu, exe) if cas == "simulateur" else '"%s"' % exe
    p = subprocess.Popen(cmd, cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=open(trace, "wb"), stderr=subprocess.STDOUT); t0 = time.time()
    while time.time() - t0 < 80 and p.poll() is None:
        time.sleep(.5)
    ferme = p.poll() is not None; duree = time.time() - t0; time.sleep(22); vus = nos()
    neuf = hashlib.sha256(open(exe, "rb").read()).hexdigest() == sha; print("=====", cas); print(open(trace, encoding="utf-8", errors="replace").read()[-1500:])
    ok = ferme and neuf and any(n == "traqueur.exe" for n, _ in vus) and not any(x for _, x in vus)
    print("ancien referme :", ferme, "en %.0f s" % duree, "| fichier = 40 :", neuf, "| nos programmes (nom, dans le simulateur) :", vus, "| demandes :", demandes[:8], "| dossier :", sorted(os.listdir(d))); print("CAS", cas, ":", "OK" if ok else "ECHEC")
    bilan = bilan and ok; tuer()
sys.exit(0 if bilan else 1)
