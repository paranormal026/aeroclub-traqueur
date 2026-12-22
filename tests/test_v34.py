# -*- coding: utf-8 -*-
"""Tests de la v34 (python tests/test_v34.py) : accident annonce par le simulateur, envoi jusqu'a la reponse, reprise apres redemarrage."""
import ast
import os
import shutil
import sys
import types
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.join(ICI, "..")
sys.path.insert(0, RACINE)
import acm_accident as A  # noqa: E402

BASE = os.path.join(os.environ.get("ACM_TEST_DOSSIER") or os.environ.get("RUNNER_TEMP") or os.path.join(ICI, "_essais"), "v34")
SOURCE = open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8").read()


class Fonction:
    def __init__(self, code=0):
        self.code, self.appels = code, []

    def __call__(self, *a):
        self.appels.append(a)
        return self.code


def faux_sim(code=0):
    f, recus = Fonction(code), []
    return types.SimpleNamespace(dll=types.SimpleNamespace(SimConnect={"SimConnect_SubscribeToSystemEvent": f}), hSimConnect=7,
                                 handle_id_event=recus.append), f, recus


class TestAccident(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(BASE, ignore_errors=True)
        os.makedirs(BASE)
        self.t, self.envois, self.rep = 1000.0, [], {"recu": True, "message": "ok"}

    def creer(self):
        def envoyer(c):
            self.envois.append(c)
            if isinstance(self.rep, Exception):
                raise self.rep
            return self.rep
        return A.Accident(BASE, envoyer, lambda *_: None, lambda: self.t)

    def pose(self, a):
        a.noter(44.1, 4.9, -2600, 5.5, 12, 95, False, "DR400")

    def test_evenement(self):
        a = self.creer(); sim, f, recus = faux_sim()
        self.assertTrue(a.brancher(sim)); self.assertEqual(f.appels, [(7, A.ID_EVENEMENT, b"Crashed")])
        sim.handle_id_event(types.SimpleNamespace(uEventID=1)); self.assertEqual(len(recus), 1); self.assertFalse(a.vu)
        self.pose(a); sim.handle_id_event(types.SimpleNamespace(uEventID=A.ID_EVENEMENT)); self.assertEqual(len(recus), 1)
        a.noter(10, 10, 0, 1, 0, 0, True, "x"); a.maj()   # avion replace ailleurs avant l'envoi : la position de l'accident reste
        self.assertEqual((self.envois[0]["lat"], self.envois[0]["vs"], self.envois[0]["age"]), (44.1, -2600, 0))
        a.maj(); self.assertEqual(len(self.envois), 1); self.assertFalse(os.path.exists(a.chemin))

    def test_rien_sans_evenement(self):
        a = self.creer(); self.pose(a)
        for _ in range(50):
            self.t += 1; a.maj()
        self.assertEqual(self.envois, [])

    def test_repete(self):
        a = self.creer(); self.pose(a); a.vu = True; a.maj(); self.t += 30; a.vu = True; a.maj(); self.assertEqual(len(self.envois), 1)
        self.t += 200; self.pose(a); a.vu = True; a.maj(); self.assertEqual(len(self.envois), 2)

    def test_coupure_puis_redemarrage(self):
        self.rep = OSError("plus de reseau"); a = self.creer(); self.pose(a); a.vu = True; a.maj(); a.maj(); self.assertEqual(len(self.envois), 1)
        self.t += 6; a.maj(); self.assertEqual(len(self.envois), 2); self.assertTrue(os.path.exists(a.chemin))
        self.t += 600; self.rep = {"recu": True}; b = self.creer(); b.maj()
        self.assertEqual(self.envois[-1]["age"], 606); self.assertIsNone(b.attente); self.assertFalse(os.path.exists(b.chemin))

    def test_abandon_et_fichier_abime(self):
        self.rep = {}; a = self.creer(); self.pose(a); a.vu = True; a.maj(); self.t += A.ABANDON_S + 1; a.maj(); self.assertIsNone(a.attente)
        open(a.chemin, "w").write("{abime"); self.assertIsNone(self.creer().attente)

    def test_position_inconnue_et_bibliotheque_differente(self):
        a = self.creer(); a.noter(0, 0, 0, 1, 0, 0, True, ""); a.vu = True; a.maj(); self.assertEqual(self.envois, [])
        self.assertFalse(a.brancher(object())); self.assertFalse(a.brancher(faux_sim(-1)[0]))

    def test_integration(self):
        ast.parse(SOURCE)
        self.assertRegex(SOURCE, r"VERSION_ACTUELLE = (3[4-9]|[4-9]\d)")
        self.assertLess(SOURCE.index("api_landing.php"), SOURCE.index("accident.noter(lat"))
        self.assertIn("accident.brancher(sim)", SOURCE)


if __name__ == "__main__":
    unittest.main(verbosity=1)
