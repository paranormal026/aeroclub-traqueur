# -*- coding: utf-8 -*-
"""Tests de la v33 du traqueur (GitHub Actions : python tests/test_v33.py, windows-latest ; en local, dossier de travail choisi par
ACM_TEST_DOSSIER). La saison suit la DATE DU SIMULATEUR (vol du 20 juillet un 9 decembre) :
 1. sans date du simulateur : mois du PC (comme la v32) ;
 2. date du simulateur recente (juillet) : mois 7 -> paquet de saison « ete » ;
 3. date de plus de 60 jours, fichier abime, mois impossible : mois du PC ;
 4. plan « saison.suivre = pc » : mois du PC meme avec une date du simulateur ;
 5. noter_date_simulateur (traqueur.py) : mois juste (annees bissextiles), fichier ecrit d'un coup, au plus toutes les 5 min ;
 6. integration : version 33, ZULU DAY OF YEAR et ZULU YEAR lus, zulu_an / zulu_jour_an envoyes.
"""
import ast
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.join(ICI, "..")
sys.path.insert(0, RACINE)
import acm_secteurs as S  # noqa: E402

BASE = os.environ.get("ACM_TEST_DOSSIER") or os.environ.get("RUNNER_TEMP") or os.path.join(RACINE, "tests", "_essais")
SOURCE = open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8").read()
CAL = {"1": "hiver", "2": "hiver", "3": "hiver", "4": "floraison", "5": "printemps", "6": "ete", "7": "ete", "8": "ete", "9": "ete",
       "10": "automne", "11": "automne", "12": "hiver"}


class Horloge:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


DECEMBRE = time.mktime((2026, 12, 9, 12, 0, 0, 0, 0, -1))


class TestMoisDesDecors(unittest.TestCase):
    def setUp(self):
        os.makedirs(BASE, exist_ok=True)
        self.d = tempfile.mkdtemp(dir=BASE)
        self.h = Horloge(DECEMBRE)
        self.g = S.Secteurs("http://127.0.0.1:9", "cle", None, lambda m: None, lambda: False, lambda: self.d, self.d, version_traqueur=33,
                            horloge=self.h)
        self.plan = {"saison": {"calendrier": CAL}}

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def date(self, mois, il_y_a=3600, brut=None):
        with open(os.path.join(self.d, "date_simulateur.json"), "w", encoding="utf-8") as f:
            f.write(brut if brut is not None else json.dumps({"an": 2026, "jour_an": 201, "mois": mois, "vu": self.h() - il_y_a}))

    def test_sans_date(self):
        self.assertEqual(self.g.mois_des_decors(self.plan), 12)

    def test_date_recente(self):
        self.date(7)
        self.assertEqual(self.g.mois_des_decors(self.plan), 7)
        self.assertEqual(CAL[str(self.g.mois_des_decors(self.plan))], "ete")

    def test_date_trop_vieille(self):
        self.date(7, il_y_a=61 * 86400)
        self.assertEqual(self.g.mois_des_decors(self.plan), 12)

    def test_fichier_abime(self):
        for brut in ("{", "[]", json.dumps({"mois": 13, "vu": DECEMBRE}), json.dumps({"mois": "x", "vu": DECEMBRE}), ""):
            self.date(0, brut=brut)
            self.assertEqual(self.g.mois_des_decors(self.plan), 12, brut)

    def test_suivre_pc(self):
        self.date(7)
        self.assertEqual(self.g.mois_des_decors({"saison": {"calendrier": CAL, "suivre": "pc"}}), 12)
        self.assertEqual(self.g.mois_des_decors({"saison": {"calendrier": CAL, "suivre": "simulateur"}}), 7)
        self.assertEqual(self.g.mois_des_decors(None), 7)


def charger_noter(dossier):
    arbre = ast.parse(SOURCE)
    garde = [n for n in arbre.body if (isinstance(n, ast.FunctionDef) and n.name == "noter_date_simulateur")
             or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in ("FICHIER_DATE_SIM", "_date_sim_ecrite") for t in n.targets))]
    assert len(garde) == 3, len(garde)
    ns = {"os": os, "json": json, "time": time, "DOSSIER_TRAQUEUR": dossier}
    exec(compile(ast.Module(body=garde, type_ignores=[]), "traqueur.py", "exec"), ns)
    return ns


class TestNoterDate(unittest.TestCase):
    def setUp(self):
        os.makedirs(BASE, exist_ok=True)
        self.d = tempfile.mkdtemp(dir=BASE)
        self.ns = charger_noter(self.d)
        self.f = os.path.join(self.d, "date_simulateur.json")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def lire(self):
        with open(self.f, encoding="utf-8") as f:
            return json.load(f)

    def test_mois(self):
        for an, ja, mois in ((2026, 201, 7), (2026, 1, 1), (2026, 365, 12), (2024, 60, 2), (2025, 60, 3), (2024, 366, 12)):
            self.ns["_date_sim_ecrite"].update(cle=None, t=0.0)
            self.ns["noter_date_simulateur"](an, ja)
            j = self.lire()
            self.assertEqual((j["an"], j["jour_an"], j["mois"]), (an, ja, mois))
            self.assertLess(abs(j["vu"] - time.time()), 60)
        self.assertFalse(os.path.exists(self.f + ".tmp"))

    def test_au_plus_toutes_les_5_min(self):
        n = self.ns["noter_date_simulateur"]
        n(2026, 201)
        t0 = os.path.getmtime(self.f); os.utime(self.f, (t0 - 100, t0 - 100))
        n(2026, 202)                                     # meme mois, moins de 5 min : pas reecrit
        self.assertEqual(self.lire()["jour_an"], 201)
        n(2026, 240)                                     # autre mois : reecrit tout de suite
        self.assertEqual(self.lire()["mois"], 8)

    def test_date_impossible(self):
        self.ns["noter_date_simulateur"](2026, 400)
        self.ns["noter_date_simulateur"](2026, 366)       # 2026 n a que 365 jours
        self.ns["noter_date_simulateur"](2026, 0)
        self.assertFalse(os.path.exists(self.f))


class TestIntegration(unittest.TestCase):
    def test_version(self):
        self.assertGreaterEqual(int(SOURCE.split("\nVERSION_ACTUELLE = ")[1][:2]), 33)   # v34 : 33 ou plus

    def test_lecture_date(self):
        self.assertIn("b'ZULU DAY OF YEAR'", SOURCE)
        self.assertIn("b'ZULU YEAR'", SOURCE)
        self.assertIn('vals["zulu_jour_an"] = int(j); vals["zulu_an"] = int(a)', SOURCE)

    def test_secteurs_utilise_la_date(self):
        src = open(os.path.join(RACINE, "acm_secteurs.py"), encoding="utf-8").read()
        self.assertIn("return modeles_et_saison(plan or {}, self.mois_des_decors(plan))", src)
        self.assertIn('"date_simulateur.json"', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
