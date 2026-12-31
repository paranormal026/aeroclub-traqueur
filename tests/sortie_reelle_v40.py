# -*- coding: utf-8 -*-
"""v40 : le vrai traqueur.exe ouvert par un faux simulateur (python tests/sortie_reelle_v40.py dist/traqueur.exe), machine jetable de GitHub seulement.
Reussi si le faux simulateur se referme sans rien garder : le traqueur tourne ailleurs, et ni lui ni le veilleur ne descendent du simulateur."""
import os, shutil, subprocess, sys, tempfile, time  # noqa: E401

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import acm_sortie as S  # noqa: E402

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("Essai reserve a la machine jetable de GitHub (il inscrirait un veilleur d'essai au demarrage de Windows).")
d = tempfile.mkdtemp(prefix="acm é sortie "); exe = os.path.join(d, "traqueur.exe"); shutil.copy(sys.argv[1], exe)
simu = os.path.join(d, "FlightSimulator2024.exe"); shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), simu)
env = dict(os.environ, LOCALAPPDATA=d, APPDATA=d, PYTHONIOENCODING="utf-8"); trace = os.path.join(d, "sortie.txt")
p = subprocess.Popen('"%s" /c "%s"' % (simu, exe), cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=open(trace, "wb"), stderr=subprocess.STDOUT)


def nos():
    t = S.table_processus(); return [(n, bool(S.ancetre_sim(pid, t))) for pid, (n, _) in t.items() if n in ("traqueur.exe", "acm_veilleur.exe")]


ferme, t0 = False, time.time()
while time.time() - t0 < 75:
    time.sleep(.5)
    if p.poll() is not None:
        ferme = True; break
explorateur = any(n == "explorer.exe" for n, _ in S.table_processus().values())
time.sleep(4); vus = nos(); print(open(trace, encoding="utf-8", errors="replace").read()[-900:]); print("faux simulateur referme :", ferme, "en %.0f s" % (time.time() - t0), "| explorateur :", explorateur, "| nos programmes (nom, dans le simulateur) :", vus)
if explorateur:
    ok = ferme and any(n == "traqueur.exe" for n, _ in vus) and not any(x for _, x in vus)
else:                                            # machine sans bureau : le traqueur doit continuer, sans ouvrir de veilleur
    ok = not ferme and any(n == "traqueur.exe" for n, _ in vus) and not any(n == "acm_veilleur.exe" for n, _ in vus)
subprocess.run(["taskkill", "/F", "/IM", "traqueur.exe", "/IM", "acm_veilleur.exe", "/IM", "FlightSimulator2024.exe"], capture_output=True)
print("SORTIE REELLE :", "OK" if ok else "ECHEC"); sys.exit(0 if ok else 1)
