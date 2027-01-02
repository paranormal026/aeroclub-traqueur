# -*- coding: utf-8 -*-
"""Tests de la v39 (python tests/test_v39.py), sans simulateur ni site :
 1. acm_etat_avion.py : l'avion rangé est noté, puis remis au chargement suivant (toujours / demander / jamais) ;
 2. acm_approche.py et la VRAIE boucle de traqueur.py (extraite du source, faux simulateur, faux site) : pendant « Refaire mon approche »,
    ni api_tracker.php, ni api_landing.php, ni api_crash.php ne sont appelés."""
import ast
import json
import math
import os
import re
import shutil
import sys
import types
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.join(ICI, "..")
REFERENCE = os.environ.get("ACM_TRAQUEUR_REF") or RACINE     # dossier des modules inchangés (acm_carburant.py)
sys.path.insert(0, REFERENCE)
sys.path.insert(0, RACINE)
import acm_approche as P  # noqa: E402
import acm_etat_avion as E  # noqa: E402

BASE = os.path.join(os.environ.get("ACM_TEST_DOSSIER") or os.environ.get("RUNNER_TEMP") or os.path.join(ICI, "_essais"), "v39")
SOURCE = open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8").read()
LFNA = (44.455, 6.0225)


class Proc:
    def __init__(self, fini, code=0):
        self.fini, self.code, self.arrete = fini, code, False

    def poll(self):
        return (self.code() if callable(self.code) else self.code) if self.arrete or self.fini() else None

    def terminate(self):
        self.arrete = True


class FauxExe:
    """AcmAvion.exe : note l'état, le remet, replace en finale."""

    def __init__(self, monde):
        self.m, self.appels, self.present_, self.code_suivi, self.a_changer, self.echec = monde, [], True, None, 7, None

    def present(self):
        return self.present_

    arreter = staticmethod(E.Lanceur.arreter)

    def lancer(self, *a):
        a = [str(x) for x in a]
        self.appels.append(a)
        m, t0 = self.m, self.m.t
        if a[0] == "--suivre":
            E.ecrire_json(a[1], {"titre": m.titre, "lat": m.lat, "lon": m.lon, "t": int(m.t), "pct": m.pct, "valeurs": {"com1": 123.5}})
            os.utime(a[1], (m.t, m.t))
            return Proc(lambda: self.code_suivi is not None or m.moteur or m.gs > 0.5, lambda: self.code_suivi or 0)
        o = E.lire_json(a[1])
        if a[0] == "--remettre":
            r = {"ok": True, "a_changer": self.a_changer, "essence_avant": m.pct, "essence_ecart": abs(m.pct - (o["essence_pct"] or 0))}
            if not o["voir"]:
                avant, m.pct = m.pct, o["essence_pct"] if o["essence"] else m.pct
                r = {"ok": True, "remis": ["radio 1"] * (self.a_changer if o["cabine"] else 0), "refuses": [], "essence": {"avant": avant, "apres": m.pct, "fait": True}, "place": "remis à sa place" if o["place"] else None}
            E.ecrire_json(a[2], r)
            return Proc(lambda: m.t >= t0 + 3)
        if a[0] == "--essence":
            m.pct = 100.0 * sum(o["reservoirs"].values()) / 50.0
            E.ecrire_json(a[2], {"ok": True})
            return Proc(lambda: m.t >= t0 + 2)
        if a[0] == "--approche":
            if self.echec:
                E.ecrire_json(a[2], {"ok": False, "raison": self.echec})
                return Proc(lambda: True)
            m.replacer(o["dist_nm"], o["ref"]["cap"], t0 + 20)
            if o.get("essence"):
                m.pct = 100.0 * sum(o["essence"].values()) / 50.0
            E.ecrire_json(a[2], {"ok": True, "seuil": [LFNA[0], LFNA[1], 500], "piste_cap": 20.0, "pente": 3.0, "ias": 72})
            return Proc(lambda: m.t >= t0 + 20)
        raise AssertionError(a)


class Monde:
    """Faux avion : vole tout droit, descend, se pose et s'arrête."""

    def __init__(self):
        self.t, self.titre, self.lat, self.lon, self.cap = 1000000.0, "ACM 250", LFNA[0], LFNA[1], 20.0
        self.alt, self.sol, self.gs, self.vs, self.moteur, self.pct, self.fictif, self.tenu = 500.0, 500.0, 0.0, 0.0, False, 40.0, False, 0

    @property
    def au_sol(self):
        return self.alt <= self.sol + 0.1

    def replacer(self, nm, cap, tenu):
        c, d = math.radians(cap + 180), nm * 1852.0
        self.lat, self.lon = LFNA[0] + d * math.cos(c) / 111320, LFNA[1] + d * math.sin(c) / (111320 * math.cos(math.radians(LFNA[0])))
        self.alt, self.cap, self.gs, self.vs, self.tenu = self.sol + 50 + d * math.tan(math.radians(3)) / 0.3048, cap, 72.0, -382.0, tenu

    def passer(self, dt=1.0):
        self.t += dt
        if self.t < self.tenu:
            return
        d, c = self.gs * 0.514444 * dt, math.radians(self.cap)
        self.lat += d * math.cos(c) / 111320
        self.lon += d * math.sin(c) / (111320 * math.cos(math.radians(self.lat)))
        if self.gs > 30:
            self.pct = max(0.0, self.pct - 0.02 * dt)
        self.alt += self.vs / 60 * dt
        if self.alt <= self.sol:
            self.alt = self.sol
            if self.vs < 0:
                self.vs = 0.0
                self.freine = True
        if self.au_sol and getattr(self, "freine", False):
            self.gs = max(0.0, self.gs - 3 * dt)
            if self.gs == 0:
                self.freine = False


# ------------------------------------------------------------------------------------------ 1. état de l'avion
class TestEtat(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(BASE, ignore_errors=True)
        os.makedirs(BASE)
        self.m = Monde()
        self.dits = []
        self.site = {"id": 77, "immat": "F-TEST", "pct": 40.0, "mode": "toujours", "partage": 0, "bloque": None}
        self.neuf()

    def neuf(self):
        self.exe = FauxExe(self.m)
        self.e = E.EtatAvion(BASE, BASE, self.dits.append, lambda: self.m.t, self.exe)

    def ctx(self, **k):
        m = self.m
        return dict({"t": m.t, "lat": m.lat, "lon": m.lon, "au_sol": m.au_sol, "gs": m.gs, "moteur": m.moteur, "titre": m.titre, "fictif": m.fictif}, **k)

    def tours(self, n, **k):
        for _ in range(n):
            self.m.passer()
            self.e.maj(self.ctx(**k), self.site)

    def ordres(self, quoi):
        return [a for a in self.exe.appels if a[0] == quoi]

    def voler_et_ranger(self):
        self.m.moteur = True
        self.tours(40)
        self.m.moteur = False
        self.tours(25)

    def recharger(self, pct=100.0):
        """Le pilote ferme le simulateur et le traqueur, puis revient plus tard : avion neuf du simulateur."""
        self.m.t += 86400
        self.m.pct = pct
        self.neuf()

    def test_noter_puis_remettre(self):
        self.tours(20)
        self.assertEqual(self.exe.appels, [])                # premier chargement : rien de noté, rien à remettre, rien noté
        self.voler_et_ranger()
        self.assertEqual(len(self.ordres("--suivre")), 1)
        self.assertEqual(self.e.index["77_" + self.e.cle.split("_")[1]]["sorti"], 0)
        self.recharger()
        self.tours(5)
        self.assertEqual(self.ordres("--remettre"), [])       # on attend que l'avion soit stable
        self.tours(20)
        self.assertEqual(len(self.ordres("--remettre")), 1)
        self.assertAlmostEqual(self.m.pct, 40.0)              # essence du site
        self.assertIn("Vous retrouvez votre avion", self.e.telemetrie()["etat_avion"]["msg"])
        self.tours(300)
        self.assertEqual(len(self.ordres("--remettre")), 1)   # une seule fois par chargement

    def test_essence_du_site_change(self):
        self.voler_et_ranger(); self.recharger(); self.site["pct"] = 85.0
        self.tours(30); self.assertAlmostEqual(self.m.pct, 85.0)

    def test_demander(self):
        self.site["mode"] = "demander"
        self.voler_et_ranger(); self.recharger(); self.tours(30)
        p = self.e.telemetrie()["etat_avion"]["prop"]
        self.assertEqual((p["immat"], p["n"], p["place"]), ("F-TEST", 7, 0)); self.assertAlmostEqual(self.m.pct, 100.0)
        self.site["ordre"] = {"n": 5, "quoi": "tout", "age": 200}; self.tours(3); self.assertAlmostEqual(self.m.pct, 100.0)   # réponse trop vieille
        self.site["ordre"] = {"n": 6, "quoi": "tout", "age": 1}; self.tours(6); self.assertAlmostEqual(self.m.pct, 40.0)
        self.assertNotIn("prop", self.e.telemetrie().get("etat_avion", {}))
        n = len(self.exe.appels); self.tours(8); self.assertEqual([a for a in self.exe.appels[n:] if a[0] == "--remettre"], [])   # le même ordre ne sert qu'une fois

    def test_demander_non_ou_depart(self):
        self.site["mode"] = "demander"
        self.voler_et_ranger(); self.recharger(); self.tours(30)
        self.site["ordre"] = {"n": 6, "quoi": "non", "age": 1}; self.tours(60); self.assertAlmostEqual(self.m.pct, 100.0)
        self.assertEqual(self.ordres("--suivre"), [])         # avion neuf refusé : il ne remplace pas l'état noté
        self.site.pop("ordre"); self.recharger(); self.tours(30); self.m.moteur = True; self.tours(5)
        self.site["ordre"] = {"n": 9, "quoi": "tout", "age": 1}; self.tours(5); self.assertEqual(len(self.ordres("--remettre")), 1)   # la comparaison seulement

    def test_deja_pareil(self):
        self.site["mode"] = "demander"
        self.voler_et_ranger(); self.recharger(40.0); self.exe.a_changer = 0; self.tours(30)
        self.assertEqual(self.e.telemetrie(), {})             # rien à changer : rien à demander

    def test_jamais_et_conditions(self):
        self.voler_et_ranger()
        for nom, change, retour in (("jamais", lambda: self.site.update(mode="jamais"), lambda: self.site.update(mode="toujours")),
                                    ("mission", lambda: self.site.update(bloque="mission en cours"), lambda: self.site.update(bloque=None)),
                                    ("autre appareil", lambda: setattr(self.m, "titre", "Autre"), lambda: setattr(self.m, "titre", "ACM 250")),
                                    ("autre avion du hangar", lambda: self.site.update(id=78), lambda: self.site.update(id=77)),
                                    ("moteur tournant", lambda: setattr(self.m, "moteur", True), None)):
            self.recharger(); change(); self.tours(30)
            self.assertEqual(self.ordres("--remettre"), [], nom)
            if retour:
                retour()

    def test_carburant_mission(self):
        self.voler_et_ranger(); self.recharger(); self.tours(30, occupe=True); self.assertEqual(self.ordres("--remettre"), [])

    def test_loin_et_place(self):
        self.voler_et_ranger(); la = self.m.lat; self.recharger(); self.m.lat = la + 0.1; self.tours(30)
        self.assertEqual(self.ordres("--remettre"), [])       # 11 km : rien
        self.site["mode"] = "demander"; self.m.lat = la; self.recharger(); self.m.lat = la + 0.005; self.tours(30)
        self.assertEqual(self.e.telemetrie()["etat_avion"]["prop"]["place"], 1)
        self.site["ordre"] = {"n": 3, "quoi": "place", "age": 0}; self.tours(6)
        self.assertTrue(E.lire_json(os.path.join(BASE, "etat_avion", "ordre.json"))["place"])

    def test_partage(self):
        self.site["partage"] = 1; self.voler_et_ranger(); self.recharger(); self.tours(30)
        self.assertFalse(E.lire_json(os.path.join(BASE, "etat_avion", "ordre.json"))["cabine"]); self.assertAlmostEqual(self.m.pct, 40.0)

    def test_vol_jamais_range(self):
        self.voler_et_ranger(); self.m.moteur = True; self.tours(20); self.recharger(); self.m.moteur = False; self.tours(30)
        self.assertEqual(self.ordres("--remettre"), [])       # reparti puis quitté moteur en marche : état inconnu

    def test_vol_recharge_meme_place(self):
        self.voler_et_ranger(); self.exe.code_suivi = 5; self.m.pct = 100.0; self.tours(1); self.exe.code_suivi = None; self.tours(20)
        self.assertEqual(len(self.ordres("--remettre")), 1); self.assertAlmostEqual(self.m.pct, 40.0)

    def test_menus(self):
        self.voler_et_ranger(); self.m.fictif = True; self.tours(10); self.m.fictif, self.m.pct = False, 100.0; self.tours(20)
        self.assertEqual(len(self.ordres("--remettre")), 1)

    def test_site_ancien_ou_programme_absent(self):
        self.site = None; self.voler_et_ranger(); self.assertEqual((self.exe.appels, self.e.telemetrie()), ([], {}))
        self.site = {"id": 77, "mode": "toujours", "pct": 40}; self.exe.present_ = False; self.voler_et_ranger(); self.assertEqual(self.exe.appels, [])


# ------------------------------------------------------------------------------------------ 2. la vraie boucle du traqueur
class FauxSite:
    def __init__(self, m):
        self.m, self.appels, self.tracker, self.entr, self.debut_ok, self.panne = m, [], {"status": "success"}, {"ok": True}, True, False

    def post(self, url, json=None, data=None, timeout=None):
        page = url.rsplit("/", 1)[1]
        corps = dict(json or data or {})
        self.appels.append((self.m.t, page, corps))
        if self.panne:
            raise OSError("réseau")
        if page == "api_entrainement.php":
            rep = {"ok": self.debut_ok, "message": "contrat en cours"} if corps.get("etat") == "debut" else dict(self.entr)
        elif page == "api_tracker.php":
            rep = dict(self.tracker)
        else:
            rep = {"message": "vu", "recu": True}
        return types.SimpleNamespace(ok=True, json=lambda: rep)

    def n(self, page, depuis=0):
        return [c for t, p, c in self.appels if p == page and t >= depuis]


class Fini(Exception):
    pass


def boucle(m, site, exe, dossier):
    """La boucle « while True » de traqueur.py, telle quelle, dans un espace de noms de faux objets."""
    arbre = ast.parse(SOURCE)
    voulus = {"position_fantome", "calculer_distance_km", "CompteurDistance", "envoyer_telemetrie_live"}
    defs = [n for n in arbre.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in voulus]
    essai = [n for n in arbre.body if isinstance(n, ast.Try) and any(isinstance(x, ast.While) for x in n.body)][-1]
    horloge = types.SimpleNamespace(time=lambda: m.t, sleep=lambda s: None)

    class Aq:
        def get(self, nom):
            r = math.radians
            return {"TITLE": m.titre.encode(), "PLANE_LATITUDE": m.lat, "PLANE_LONGITUDE": m.lon, "PLANE_ALTITUDE": m.alt, "PLANE_ALT_ABOVE_GROUND": m.alt - m.sol, "AIRSPEED_INDICATED": m.gs,
                    "VERTICAL_SPEED": m.vs, "SIM_ON_GROUND": 1 if m.au_sol else 0, "GENERAL_ENG_COMBUSTION:1": 1 if m.moteur else 0, "G_FORCE": 1.0, "FUEL_TOTAL_QUANTITY": m.pct / 2, "FUEL_TOTAL_CAPACITY": 50.0,
                    "GROUND_VELOCITY": m.gs, "PLANE_HEADING_DEGREES_TRUE": r(m.cap), "FUEL_TANK_LEFT_MAIN_CAPACITY": 25.0, "FUEL_TANK_RIGHT_MAIN_CAPACITY": 25.0,
                    "FUEL_TANK_LEFT_MAIN_QUANTITY": m.pct / 4, "FUEL_TANK_RIGHT_MAIN_QUANTITY": m.pct / 4}.get(nom)

        def set(self, *a):
            raise AssertionError("le traqueur ne doit rien écrire lui-même")

    import acm_carburant
    rien = types.SimpleNamespace(verifier=lambda **k: None, maj=lambda *a, **k: None, mettre_a_jour=lambda: None, reinitialiser=lambda: None, appliquer=lambda *a: None, afficher_annonce=lambda *a: None)

    class Accident:
        vu = False
        notes = envois = 0

        def noter(self, *a):
            pass

        def maj(self):
            if self.vu:
                self.vu = False
                site.post("x/api_crash.php", data={"lat": m.lat})

    ns = {"__name__": "essai", "time": horloge, "math": math, "os": os, "json": json, "sys": types.SimpleNamespace(argv=[os.path.join(dossier, "traqueur.py")]), "requests": site, "BASE_URL": "x", "API_TOKEN": "secret",
          "print": lambda *a, **k: None, "journal": m.dits.append, "SURVEILLANCE": rien, "touche_console_commandes": lambda: None, "MAJ_EN_ATTENTE": [], "get_exam_status": lambda: {"exam_active": 0, "vac_points": {}},
          "exam_status": {"exam_active": 0, "vac_points": {}}, "dernier_check_exam": m.t, "dernier_check_titre": 0.0, "titre_avion": "", "aq": Aq(), "sim": None, "carburant_missions": acm_carburant.Carburant(dossier, lambda *_: None, lambda: m.t),
          "etat_precedent_sol": 1, "derniere_vitesse_verticale": 0.0, "derniere_agl": 0.0, "derniere_pos": None, "effets_mission": rien, "pilotage": rien, "services_sol": rien, "lanceur_panneaux": rien, "panneaux_a_part": types.SimpleNamespace(vu=lambda: None, pause=lambda: None), "temoin": types.SimpleNamespace(etape=lambda n: None),   # v41
          "plan_simulateur": rien,
          "pannes_reelles": rien, "acm_annonce": rien, "lire_fdm": lambda aq, sim, extra: extra.update(zulu_s=m.t % 86400), "points_valides": set(), "total_distance_nm": 0.0, "DOSSIER_SOL": os.path.join(dossier, "absent"), "accident": Accident()}
    ns["etat_avion"] = E.EtatAvion(dossier, dossier, m.dits.append, lambda: m.t, exe)
    ns["entrainement"] = P.Entrainement(dossier, dossier, lambda c: site.post("x/api_entrainement.php", json=dict(c, api_token="secret")).json(), m.dits.append, lambda: m.t, exe)
    exec(compile(ast.Module(body=defs, type_ignores=[]), "traqueur.py", "exec"), ns)
    ns["compteur_distance"] = ns["CompteurDistance"]()
    tant = [n for n in essai.body if isinstance(n, ast.While)][0]
    tant.test = ast.copy_location(ast.Call(func=ast.Name(id="_encore", ctx=ast.Load()), args=[], keywords=[]), tant.test)
    code = compile(ast.fix_missing_locations(ast.Module(body=[tant], type_ignores=[])), "traqueur.py", "exec")

    def tours(n, avant=None):
        reste = [n]

        def encore():
            if reste[0] <= 0:
                return False
            reste[0] -= 1
            m.passer()
            if avant:
                avant()
            return True
        ns["_encore"] = encore
        exec(code, ns)
    return ns, tours


class TestBoucle(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(BASE, ignore_errors=True)
        os.makedirs(BASE)
        self.m = Monde(); self.m.dits = []; self.m.moteur = True
        self.exe, self.site = FauxExe(self.m), FauxSite(self.m)
        self.ns, self.tours = boucle(self.m, self.site, self.exe, BASE)

    def atterrir(self):
        """Vrai vol : finale, posé, arrêt."""
        self.m.replacer(1.0, 20.0, 0); self.ns["derniere_pos"] = (self.m.lat, self.m.lon); self.ns["etat_precedent_sol"] = 0
        self.tours(150); self.assertTrue(self.m.au_sol); self.assertEqual(self.m.gs, 0)

    def demander(self, dist=3, ident="e1"):
        self.site.tracker["entrainement"] = {"id": ident, "dist": dist, "icao": ["LFNA"]}
        self.tours(1); self.site.tracker.pop("entrainement")

    def test_vol_normal_inchange(self):
        self.atterrir()
        self.assertEqual(len(self.site.n("api_landing.php")), 1); self.assertGreaterEqual(len(self.site.n("api_tracker.php")), 149); self.assertEqual(self.site.n("api_entrainement.php"), [])
        self.assertEqual(self.site.n("api_tracker.php")[-1]["entr"]["touche"], 1); self.assertNotIn("contexte", json.dumps(self.site.n("api_tracker.php")[-1]))

    def test_entrainement_complet(self):
        self.atterrir(); t0, pct0, dist0 = self.m.t, self.m.pct, self.ns["total_distance_nm"]
        self.demander(); t1 = self.m.t
        self.assertTrue(self.ns["entrainement"].actif); d = self.site.n("api_entrainement.php")[0]
        self.assertEqual((d["etat"], d["origine"], d["ref"]["touche"]), ("debut", "sol", 1)); self.assertLess(abs(d["ref"]["cap"] - 20), 0.1)
        self.tours(100); self.assertFalse(self.m.au_sol)      # en finale
        self.site.entr["ordre"] = {"id": "e2", "dist": 1.5}; self.tours(3); self.site.entr.pop("ordre")
        self.assertEqual(len([a for a in self.exe.appels if a[0] == "--approche"]), 2)
        self.tours(140); self.assertTrue(self.m.au_sol); self.assertEqual(self.ns["entrainement"].poses, 1)
        self.assertTrue(any("Posé à -" in x and "après le seuil" in x and "Rien n'est compté" in x for x in self.m.dits), self.m.dits)
        self.tours(90); self.assertFalse(self.ns["entrainement"].actif)
        fin = [c for c in self.site.n("api_entrainement.php") if c["etat"] == "fin"]; self.assertEqual(len(fin), 1); self.assertEqual(fin[0]["paquet"]["on_ground"], 1); t2 = [t for t, p, c in self.site.appels if c.get("etat") == "fin"][0]
        # LE point important : entre le début et la fin, aucun appel qui compte quelque chose
        self.assertEqual({p for t, p, c in self.site.appels if t1 < t <= t2}, {"api_entrainement.php"})
        self.assertEqual(len(self.site.n("api_landing.php")), 1)          # le vrai atterrissage d'avant seulement
        self.assertAlmostEqual(self.m.pct, pct0, places=1)                # essence d'avant remise
        n = len(self.site.n("api_tracker.php")); self.tours(5); self.assertEqual(len(self.site.n("api_tracker.php")), n + 5)
        self.assertEqual(len(self.site.n("api_landing.php")), 1); self.assertAlmostEqual(self.ns["total_distance_nm"], dist0, places=3)
        self.assertFalse(os.path.exists(self.ns["entrainement"].f_essence))

    def test_refus_du_site_ou_du_programme(self):
        self.atterrir(); self.site.debut_ok = False; self.demander(); la = self.m.lat; self.tours(5)
        self.assertFalse(self.ns["entrainement"].actif); self.assertEqual([a for a in self.exe.appels if a[0] == "--approche"], []); self.assertEqual(self.m.lat, la)
        self.site.debut_ok = True; self.site.panne = True; self.demander(ident="e3"); self.site.panne = False; self.assertFalse(self.ns["entrainement"].actif)
        self.exe.echec = "moteur arrêté"; self.demander(ident="e4"); self.assertTrue(self.ns["entrainement"].actif); self.tours(6); self.assertFalse(self.ns["entrainement"].actif)
        self.assertEqual(len(self.site.n("api_landing.php")), 1)

    def test_jamais_sans_passage_ni_moteur(self):
        self.tours(5); self.demander(); self.assertFalse(self.ns["entrainement"].actif); self.assertEqual(self.site.n("api_entrainement.php")[0]["etat"], "refus")
        self.atterrir(); self.m.moteur = False; self.tours(3); self.demander(ident="e5"); self.assertFalse(self.ns["entrainement"].actif)

    def test_fin_demandee_en_vol(self):
        self.atterrir(); self.demander(1.5); self.tours(40); self.site.entr["ordre"] = {"id": "e9", "quoi": "fin"}; self.tours(4); self.site.entr.pop("ordre")
        self.assertTrue(self.ns["entrainement"].actif)        # pas avant d'être posé
        self.tours(90); self.assertFalse(self.ns["entrainement"].actif); self.assertEqual(len(self.site.n("api_landing.php")), 1)

    def test_accident_pendant_entrainement(self):
        self.atterrir(); self.demander(); self.tours(60)
        self.ns["accident"].vu = True; self.tours(5); self.assertEqual(self.site.n("api_crash.php"), []); self.assertTrue(any("rien n'est compté" in x for x in self.m.dits))
        self.m.lat, self.m.lon, self.m.alt, self.m.gs, self.m.vs = LFNA[0], LFNA[1], 500.0, 0.0, 0.0; self.tours(3)      # le simulateur recharge le vol
        self.assertFalse(self.ns["entrainement"].actif); self.tours(5); self.assertEqual(self.site.n("api_crash.php"), []); self.assertEqual(len(self.site.n("api_landing.php")), 1)
        self.ns["accident"].vu = True; self.tours(1); self.assertEqual(len(self.site.n("api_crash.php")), 1)                # hors entraînement : comme avant

    def test_oubli_en_vol(self):
        self.atterrir(); self.demander(); self.tours(30); self.m.vs, self.m.gs = 500.0, 120.0
        self.tours(1000); self.assertFalse(self.ns["entrainement"].actif); self.assertEqual([c for c in self.site.n("api_entrainement.php") if c["etat"] == "fin"][0]["paquet"]["on_ground"], 0)
        n = len(self.site.n("api_tracker.php")); self.tours(5); self.assertEqual(len(self.site.n("api_tracker.php")), n + 5)

    def test_site_coupe_pendant_la_fin(self):
        self.atterrir(); self.demander(1.5); self.tours(110); self.assertTrue(self.m.au_sol); self.site.panne = True; self.tours(90); self.assertFalse(self.ns["entrainement"].actif)
        self.assertEqual(len(self.site.n("api_landing.php")), 1)

    def test_remise_de_gaz(self):
        self.m.replacer(1.0, 20.0, 0); self.ns["derniere_pos"] = (self.m.lat, self.m.lon); self.ns["etat_precedent_sol"] = 0
        self.tours(50); self.assertFalse(self.m.au_sol); self.m.vs = 700.0; self.tours(30); r = self.ns["entrainement"].ref
        self.assertEqual(r["touche"], 0); self.demander(); self.assertEqual([c for c in self.site.n("api_entrainement.php") if c["etat"] == "debut"][0]["origine"], "vol")

    def test_essence_apres_un_arret_du_traqueur(self):
        self.atterrir(); pct = self.m.pct; self.demander(); self.tours(60); self.m.pct -= 5
        self.ns, self.tours = boucle(self.m, self.site, self.exe, BASE); self.m.replacer(0.1, 20.0, 0); self.tours(80); self.assertAlmostEqual(self.m.pct, pct, places=1)

    def test_avion_note_apres_entrainement(self):
        self.site.tracker["etat_avion"] = {"id": 77, "immat": "F-TEST", "pct": 40.0, "mode": "toujours"}
        self.atterrir(); self.demander(1.5); self.tours(110); self.m.moteur = False; self.tours(30); self.assertFalse(self.ns["entrainement"].actif)
        self.assertEqual(len([a for a in self.exe.appels if a[0] == "--suivre"]), 1)

    def test_jeton_jamais_dans_le_paquet(self):
        self.atterrir(); self.demander(); self.assertNotIn("api_token", self.site.n("api_entrainement.php")[0]["paquet"])


class TestSource(unittest.TestCase):
    def test_version_et_ordre(self):
        self.assertGreaterEqual(int(re.search(r"VERSION_ACTUELLE = (\d+)", SOURCE).group(1)), 39)
        self.assertLess(SOURCE.index("entrainement.tour(contexte"), SOURCE.index("api_landing.php\", data"))
        self.assertTrue(re.search(r'PROGRAMMES_SOL_ACM = .*"acmavion.exe"', SOURCE))


if __name__ == "__main__":
    unittest.main(verbosity=1)
