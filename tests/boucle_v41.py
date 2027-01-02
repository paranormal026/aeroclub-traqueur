# -*- coding: utf-8 -*-
"""Fait tourner la VRAIE boucle principale de traqueur.py avec un faux simulateur et un faux site (rien d'autre n'est execute :
ni verrou, ni mise a jour, ni Community). Sert a test_v41.py et aux bancs d'atelier.
    jouer(dossier_source, duree, processus=None) -> {"envois": [...], "atterrissages": [...], "journal": [...], "examens": [...]}"""
import ast, builtins, math, os, sys, threading, time, types  # noqa: E401
from unittest import mock


class Vol:
    """Roulage 3 s, decollage, 5 s en l'air, atterrissage, arret."""
    def __init__(self, duree):
        self.t0, self.duree, self.gel = time.monotonic(), duree, None

    def t(self):
        return time.monotonic() - self.t0

    def get(self, nom):
        t = self.t()
        if t > self.duree:
            raise KeyboardInterrupt
        if self.gel and self.gel[0] <= t < self.gel[1]:
            time.sleep(self.gel[1] - t)
        air = 3 <= t < 8
        return {"TITLE": b"ACM essai", "PLANE_LATITUDE": 45.0 + t * 1e-4, "PLANE_LONGITUDE": 5.0, "PLANE_ALTITUDE": 2000.0 + (50 if air else 0),
                "PLANE_ALT_ABOVE_GROUND": 50.0 if air else 0.0, "AIRSPEED_INDICATED": 70.0 if t < 8 else 20.0, "VERTICAL_SPEED": -150.0 if air else 0.0,
                "SIM_ON_GROUND": 0.0 if air else 1.0, "GENERAL_ENG_COMBUSTION:1": 1.0, "G_FORCE": 1.0, "FUEL_TOTAL_QUANTITY": 20.0 - t / 100,
                "FUEL_TOTAL_CAPACITY": 30.0, "GROUND_VELOCITY": 70.0 if t < 8 else 20.0, "PLANE_HEADING_DEGREES_TRUE": 2.0}.get(nom, 0.0)


def boucle(dossier):
    """(code de la boucle principale, noms qu'elle lit) tires de traqueur.py."""
    arbre = ast.parse(open(os.path.join(dossier, "traqueur.py"), encoding="utf-8").read())
    bloc = [n for n in arbre.body if isinstance(n, ast.Try) and n.body and isinstance(n.body[0], ast.While)]
    assert len(bloc) == 1
    noms = {n.id for n in ast.walk(bloc[0]) if isinstance(n, ast.Name)}
    return compile(ast.Module(body=bloc, type_ignores=[]), "traqueur.py", "exec"), noms


def jouer(dossier, duree=12.0, processus=None, gel=None, limite=20.0):
    avant = {m: sys.modules.pop(m) for m in list(sys.modules) if m.startswith("acm_")}
    sys.path.insert(0, dossier)
    try:
        import acm_panneaux, acm_robustesse, acm_sortie  # noqa: E401,F401
    finally:
        sys.path.remove(dossier)
    lire = processus or acm_panneaux.processus_en_cours
    code, noms = boucle(dossier)
    vol = Vol(duree); vol.gel = gel
    r = {"envois": [], "atterrissages": [], "journal": [], "examens": [], "verifs": []}
    e = {n: mock.MagicMock(name=n) for n in noms if not hasattr(builtins, n)}

    def journal(x):
        r["journal"].append((round(vol.t(), 1), x))

    def examen():
        r["examens"].append(round(vol.t(), 1)); return {}

    def envoyer(d):
        r["envois"].append((round(vol.t(), 1), d["on_ground"])); return {"ambiance": None}

    def poster(url, **k):
        r["atterrissages"].append(round(vol.t(), 1)); return mock.MagicMock()

    lanceur = acm_panneaux.LanceurPanneaux("X", lambda: {}, journal, lister=lambda: ["USB\\VID_06A3&PID_0D05\\1"], verrou=lambda: True,
                                           processus=lambda: dict(lire(), **{"flightsimulator2024.exe": [1]}), lancer=lambda a, d: None, existe=lambda p: True)
    lanceur.proc, lanceur.etat = types.SimpleNamespace(poll=lambda: None), "lance"     # notre programme de panneaux tourne
    vrai = lanceur.maj
    lanceur.maj = lambda: (r["verifs"].append(round(vol.t(), 1)), vrai())[1]
    e.update(time=time, math=math, os=os, sys=types.SimpleNamespace(argv=[os.path.join(os.environ.get("TEMP", "."), "x")]), aq=vol, sim=object(),
             journal=journal, print=lambda *a, **k: None, get_exam_status=examen, envoyer_telemetrie_live=envoyer,
             requests=types.SimpleNamespace(post=poster), lanceur_panneaux=lanceur, MAJ_EN_ATTENTE={}, dernier_check_exam=0.0, dernier_check_titre=0.0,
             exam_status={}, titre_avion="", etat_precedent_sol=1, derniere_vitesse_verticale=0.0, derniere_agl=0.0, derniere_pos=None,
             points_valides=set(), total_distance_nm=0.0, calculer_distance_km=lambda a, b, c, d: 0.0, position_fantome=lambda *a: False,
             DOSSIER_SOL="Z:\\rien", BASE_URL="http://x", API_TOKEN="x", open=mock.mock_open(), json=mock.MagicMock())
    e["entrainement"].tour.return_value = False; e["entrainement"].telemetrie.return_value = {}; e["entrainement"].actif = False
    e["etat_avion"].telemetrie.return_value = {}; e["carburant_missions"].telemetrie.return_value = {}
    if hasattr(acm_panneaux, "PanneauxAPart"):
        e["panneaux_a_part"] = acm_panneaux.PanneauxAPart(lanceur); e["temoin"] = acm_robustesse.TemoinBoucle(journal=journal, limite=limite)
    try:
        exec(code, e)
    finally:
        sys.modules.update(avant)
        if hasattr(acm_panneaux, "PanneauxAPart"):
            e["panneaux_a_part"].arreter()
    return r


if __name__ == "__main__":
    # python boucle_v41.py <dossier des sources> <durée> [faux tasklist.exe qui se bloque] [sans-instantane]
    import subprocess
    vrai_run = subprocess.run
    if len(sys.argv) > 3:
        subprocess.run = lambda a, **k: vrai_run([sys.argv[3]] + list(a[1:]) if a[0] == "tasklist" else a, **k)
    if "sans-instantane" in sys.argv:      # Windows ne donne pas l'instantané : secours tasklist
        sys.path.insert(0, sys.argv[1]); import acm_sortie; fausse = lambda: {}
        import builtins as _b; vrai_import = _b.__import__

        def importer(nom, *a, **k):
            m = vrai_import(nom, *a, **k)
            if nom == "acm_sortie":
                m.table_processus = fausse
            return m
        _b.__import__ = importer
    r = jouer(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 12.0)
    t = [x for x, _ in r["envois"]]
    print("messages au site :", len(t), "| plus long silence : %.1f s" % max(b - a for a, b in zip([0.0] + t, t + [float(sys.argv[2])])),
          "| en l'air vus :", sum(1 for _, s in r["envois"] if s == 0), "| atterrissages :", r["atterrissages"], "| panneaux vérifiés à :", r["verifs"])
    for l in r["journal"]:
        print("  journal", l)
    sys.stdout.flush(); os._exit(0)
