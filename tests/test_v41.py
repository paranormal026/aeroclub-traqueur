# -*- coding: utf-8 -*-
"""Tests de la v41 (python tests/test_v41.py) : les panneaux ne retiennent plus la boucle qui parle au site (02/01/2027)."""
import ast, os, re, subprocess, sys, threading, time, types, unittest  # noqa: E401
from unittest import mock

RACINE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, RACINE); sys.path.insert(0, os.path.join(RACINE, "tests"))
import acm_panneaux as P  # noqa: E402
import acm_robustesse as R  # noqa: E402
import acm_sortie as S  # noqa: E402
import boucle_v41 as B  # noqa: E402



def lire(f):
    with open(os.path.join(RACINE, f), encoding="utf-8") as x:
        return x.read()


SOURCE = lire("traqueur.py")
SIM = {"flightsimulator2024.exe": [7]}


class TestBoucle(unittest.TestCase):
    """La vraie boucle principale, avec un vol de huit secondes et un site factices."""
    def verifier(self, r, silence):
        t = [x for x, _ in r["envois"]]
        self.assertGreaterEqual(len(t), 8); self.assertLess(max(b - a for a, b in zip([0.0] + t, t)), silence)
        self.assertGreaterEqual(sum(1 for _, sol in r["envois"] if sol == 0), 3, "le vol est vu"); self.assertEqual(len(r["atterrissages"]), 1)

    def test_panneaux_bloques_pour_toujours(self):
        r = B.jouer(RACINE, 11.0, processus=lambda: threading.Event().wait() or {})
        self.verifier(r, 2.5); self.assertEqual(r["verifs"], [])

    def test_panneaux_normaux(self):
        r = B.jouer(RACINE, 11.0, processus=lambda: dict(SIM))
        self.verifier(r, 2.5); self.assertGreaterEqual(len(r["verifs"]), 3); self.assertEqual(r["journal"], [])

    def test_etape_nommee_au_journal(self):
        """Une autre attente (ici le simulateur qui ne repond plus pendant 5 s) : le journal dit laquelle, puis que la boucle repart."""
        r = B.jouer(RACINE, 12.0, processus=lambda: dict(SIM), gel=(4.0, 9.0), limite=2.0)
        textes = [x for _, x in r["journal"]]
        self.assertEqual(len(textes), 2, textes); self.assertIn("simulateur : ", textes[0]); self.assertIn("⏳", textes[0]); self.assertIn("reparti après", textes[1])


class TestAPart(unittest.TestCase):
    def monter(self, procs, silence=60.0):
        self.h, self.appels = [100.0], []
        l = types.SimpleNamespace(simulateur_ouvert=lambda: bool(procs), maj=lambda: self.appels.append(self.h[0]) or "lance")
        return P.PanneauxAPart(l, horloge=lambda: self.h[0], silence=silence)

    def test_silence_et_pause(self):
        p = self.monter(SIM); self.assertIsNone(p.verifier(), "jamais connecte")
        with mock.patch("threading.Thread"):
            p.vu(); self.assertEqual(p.verifier(), "lance"); self.h[0] += 59; self.assertEqual(p.verifier(), "lance"); self.h[0] += 2; self.assertIsNone(p.verifier())
            p.vu(); self.assertEqual(p.verifier(), "lance"); p.pause(); self.assertIsNone(p.verifier()); self.assertEqual(len(self.appels), 3)

    def test_simulateur_ferme(self):
        p = self.monter({})
        with mock.patch("threading.Thread"):
            p.vu()
        self.assertIsNone(p.verifier(), "simulateur fermé : rien n'est lancé"); self.assertEqual(self.appels, [])

    def test_fil_unique_et_remplace(self):
        p = self.monter(SIM); p.pas = 0.02; p.vu(); f = p.fil; p.vu(); self.assertIs(p.fil, f); self.assertTrue(f.daemon)
        time.sleep(0.2); self.assertGreater(len(self.appels), 2); p.arreter(); f.join(2); self.assertFalse(f.is_alive())
        p.fin.clear(); p.vu(); self.assertIsNot(p.fil, f); p.arreter()

    def test_erreur_sans_consequence(self):
        p = self.monter(SIM); p.pas = 0.02; n = []

        def casse():
            n.append(1); raise RuntimeError("x")
        p.lanceur.maj = casse; p.vu(); time.sleep(0.2); self.assertTrue(p.fil.is_alive()); self.assertGreater(len(n), 1); p.arreter()


class TestProcessus(unittest.TestCase):
    def test_instantane_d_abord(self):
        with mock.patch.object(S, "table_processus", lambda: {7: ("flightsimulator2024.exe", 1), 8: ("a.exe", 1), 9: ("a.exe", 1)}), mock.patch("subprocess.run") as run:
            self.assertEqual(P.processus_en_cours(), {"flightsimulator2024.exe": [7], "a.exe": [8, 9]}); run.assert_not_called()

    def test_secours_limite(self):
        for table in (lambda: {}, mock.Mock(side_effect=OSError("refus"))):
            with mock.patch.object(S, "table_processus", table), mock.patch("subprocess.run", return_value=types.SimpleNamespace(stdout='"Spad.exe","12","x"\n')) as run:
                self.assertEqual(P.processus_en_cours(), {"spad.exe": [12]}); self.assertEqual(run.call_args.kwargs["timeout"], 10)

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_memes_programmes_que_tasklist(self):
        t = time.perf_counter(); a = P.processus_en_cours(); d = time.perf_counter() - t; self.assertLess(d, 1.0)
        with mock.patch.object(S, "table_processus", lambda: {}):
            b = P.processus_en_cours()
        communs = {"svchost.exe", "csrss.exe", "explorer.exe", "lsass.exe"} & set(b); self.assertTrue(communs)
        for n in communs:
            self.assertTrue(set(a[n]) & set(b[n]), n)

    def charger(self):
        arbre = ast.parse(SOURCE); e = {}
        bloc = [n for n in arbre.body if (isinstance(n, ast.FunctionDef) and n.name == "msfs_ouvert") or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_MSFS_VU")]
        exec(compile(ast.Module(body=bloc, type_ignores=[]), "t", "exec"), e); return e["msfs_ouvert"]

    def test_msfs_ouvert(self):
        f = self.charger()
        with mock.patch.object(P, "processus_en_cours", lambda: {}):
            self.assertFalse(f())
        with mock.patch.object(P, "processus_en_cours", lambda: dict(SIM)):
            self.assertTrue(f())
        with mock.patch.object(P, "processus_en_cours", mock.Mock(side_effect=subprocess.TimeoutExpired("tasklist", 10))):
            self.assertTrue(f(), "Windows ne répond pas : jamais « fermé » en plein vol")


class TestTemoin(unittest.TestCase):
    def test_une_ligne_par_attente(self):
        h, j = [0.0], []
        with mock.patch("threading.Thread"):
            w = R.TemoinBoucle(journal=j.append, limite=20, horloge=lambda: h[0]); w.etape("A"); h[0] = 19; self.assertIsNone(w.regarder())
            h[0] = 21; self.assertIn("étape : A", w.regarder()); h[0] = 90; self.assertIsNone(w.regarder())
            w.etape("B"); self.assertIn("90 s", w.regarder()); h[0] = 95; self.assertIsNone(w.regarder()); self.assertEqual(len(j), 2)
            w.etape(None); h[0] = 9999; self.assertIsNone(w.regarder(), "attente normale du simulateur")


class TestSources(unittest.TestCase):
    def test_version(self):
        self.assertGreaterEqual(int(re.search(r"^VERSION_ACTUELLE = (\d+)", SOURCE, re.M).group(1)), 41)

    def test_aucune_attente_sans_limite(self):
        for f in ("traqueur.py", "acm_panneaux.py", "acm_sortie.py", "acm_etat_avion.py", "acm_approche.py", "acm_carburant.py", "acm_annonce.py"):
            for n in ast.walk(ast.parse(lire(f))):
                if isinstance(n, ast.Call) and ast.unparse(n.func) in ("subprocess.run", "subprocess.check_output", "subprocess.call", "requests.get", "requests.post"):
                    self.assertIn("timeout", {k.arg for k in n.keywords}, f"{f} ligne {n.lineno}")

    def test_boucle(self):
        b = SOURCE[SOURCE.index("    while True:\n        try:\n            temoin.etape("):]
        self.assertNotIn("lanceur_panneaux.maj()", b); self.assertIn("panneaux_a_part.vu()", b)
        self.assertLess(b.index("panneaux_a_part.pause()"), b.index("sim, aq = connecter_simconnect()"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
