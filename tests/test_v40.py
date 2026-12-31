# -*- coding: utf-8 -*-
"""Tests de la v40 (python tests/test_v40.py) : nos programmes ne retiennent plus le simulateur (acm_sortie.py)."""
import os, re, shutil, subprocess, sys, tempfile, time, unittest  # noqa: E401

RACINE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, RACINE)
import acm_sortie as S  # noqa: E402

SOURCE = open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8").read()
VEILLEUR = open(os.path.join(RACINE, "acm_veilleur.py"), encoding="utf-8").read()


class Horloge:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def dormir(self, s):
        self.t += s


class TestContexte(unittest.TestCase):
    def ou(self, table, pid=10, paquet="", nee=None):
        return S.dans_le_simulateur(lambda: paquet, lambda: table, nee or (lambda p: None), pid)

    def test_paquets(self):
        for p in ("Microsoft.Limitless_1.8.9.0_x64__8wekyb3d8bbwe", "Microsoft.FlightSimulator_1.38.2.0_x64__8wekyb3d8bbwe"):
            self.assertTrue(self.ou({}, paquet=p), p)
        for p in ("", "Microsoft.WindowsTerminal_1.0_x64__8wekyb3d8bbwe", "Claude_1.0_x64__abc", "Autre.Microsoft.Limitless_1_x64__z"):
            self.assertEqual(self.ou({}, paquet=p), "", p)

    def test_familles(self):
        t = {1: ("explorer.exe", 0), 2: ("flightsimulator2024.exe", 1), 3: ("traqueur.exe", 2), 10: ("traqueur.exe", 3), 11: ("acm_veilleur.exe", 10), 20: ("traqueur.exe", 1), 21: ("traqueur.exe", 20)}
        self.assertIn("flightsimulator2024", self.ou(t, 10)); self.assertTrue(self.ou(t, 11)); self.assertEqual(self.ou(t, 21), "")
        t[2] = ("flightsimulator.exe", 1); self.assertTrue(self.ou(t, 10), "MSFS 2020")
        t[2] = ("steam.exe", 1); self.assertEqual(self.ou(t, 10), "", "Steam seul n'est pas le simulateur")

    def test_numero_reutilise(self):
        t = {2: ("flightsimulator2024.exe", 1), 10: ("traqueur.exe", 2)}
        self.assertEqual(self.ou(t, 10, nee=lambda p: {2: 900, 10: 100}[p]), "", "simulateur ouvert APRES le traqueur : pas son parent")
        self.assertTrue(self.ou(t, 10, nee=lambda p: {2: 100, 10: 900}[p]))

    def test_table_tordue(self):
        self.assertEqual(self.ou({10: ("a", 11), 11: ("b", 10)}, 10), ""); self.assertEqual(self.ou({}, 10), ""); self.assertEqual(self.ou({10: ("a", 10)}, 10), "")

        def casse():
            raise OSError("refus")
        self.assertEqual(S.dans_le_simulateur(casse, casse, pid=10), "")


class TestSortie(unittest.TestCase):
    def jouer(self, verrou, raison="ouvert par flightsimulator2024.exe", relance=False, ouvrir=None):
        h, self.ouverts, self.msg = Horloge(), [], []

        def ouvre(x):
            self.ouverts.append((x, h.t))
            if ouvrir:
                ouvrir()
        r = S.sortir("C:\\x\\traqueur.exe", lambda: verrou(h.t, self.ouverts), relance, raison, ouvre, self.msg.append, h, h.dormir)
        self.fini = h.t
        return r

    def test_ouvert_par_le_pilote(self):
        self.assertEqual(self.jouer(lambda t, o: False, raison=""), "dehors"); self.assertEqual((self.ouverts, self.msg), ([], []))

    def test_sortie_normale(self):
        self.assertEqual(self.jouer(lambda t, o: bool(o) and t >= 4), "sorti"); self.assertEqual(len(self.ouverts), 1); self.assertLess(self.fini, 5)

    def test_traqueur_deja_ouvert(self):
        self.assertEqual(self.jouer(lambda t, o: True), "deja"); self.assertEqual(self.ouverts, [])

    def test_apres_mise_a_jour(self):
        """L'ancien traqueur garde le verrou 5 s et annulerait la mise a jour si le nouveau se fermait avant."""
        self.assertEqual(self.jouer(lambda t, o: t < 5.5 or (bool(o) and t > o[0][1] + 3), relance=True), "sorti"); self.assertGreaterEqual(self.ouverts[0][1], 5.5); self.assertGreater(self.fini, 5.5)
        self.assertEqual(self.jouer(lambda t, o: True, relance=True), "reste"); self.assertEqual(self.ouverts, [])

    def test_telecharge_a_la_main(self):
        self.assertEqual(S.sortir("x.exe", lambda: False, False, "essai", self.fail, print, marque=lambda e: True), "reste"); self.assertEqual(S.sortir("x.exe", lambda: True, False, "essai", self.fail, print, marque=lambda e: True), "deja")
        d = tempfile.mkdtemp(); x = os.path.join(d, "t.exe"); open(x, "w").close()
        if os.name == "nt":
            self.assertFalse(S.vient_d_internet(x))
            with open(x + ":Zone.Identifier", "w") as f:
                f.write("[ZoneTransfer]\nZoneId=3\n")
            self.assertTrue(S.vient_d_internet(x))
        shutil.rmtree(d, ignore_errors=True)

    def test_explorateur_absent(self):
        self.assertEqual(self.jouer(lambda t, o: False), "reste"); self.assertLessEqual(self.fini, S.ATTENTE_NOUVEAU_S + 1); self.assertEqual(len(self.ouverts), 1, "un seul essai, jamais de boucle")

        def refus():
            raise OSError("introuvable")
        self.assertEqual(self.jouer(lambda t, o: False, ouvrir=refus), "reste"); self.assertLess(self.fini, 1)


@unittest.skipUnless(os.name == "nt", "Windows")
class TestVraisProgrammes(unittest.TestCase):
    """Un faux simulateur (copie de cmd.exe) ouvre vraiment Python : la parente doit etre reconnue, et pas hors de lui."""
    NOM = "acm_faux_simu.exe"
    CODE = "import sys; sys.path.insert(0, sys.argv[1]); import acm_sortie as S; open(sys.argv[2], 'w').write(S.dans_le_simulateur(noms=('acm_faux_simu.exe',)) or 'non')"

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="acm é sortie "); self.s = os.path.join(self.d, "r.txt"); self.py = os.path.join(self.d, "p.py"); self.ecrire(self.py, self.CODE)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def ecrire(self, f, t):
        with open(f, "w") as h:
            h.write(t)

    def lire(self, f):
        with open(f) as h:
            return h.read()

    def test_parente(self):
        faux = os.path.join(self.d, self.NOM); shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), faux)
        subprocess.run('"%s" /c ""%s" "%s" "%s" "%s""' % (faux, sys.executable, self.py, RACINE, self.s), timeout=60); self.assertEqual(self.lire(self.s), "ouvert par " + self.NOM)
        subprocess.run([sys.executable, self.py, RACINE, self.s], timeout=60); self.assertEqual(self.lire(self.s), "non")

    def test_naissance(self):
        self.assertIsNotNone(S.naissance(os.getpid())); self.assertIsNone(S.naissance(4_000_000_000 % 2**31)); self.assertIn(os.getpid(), S.table_processus())


class TestBranchement(unittest.TestCase):
    def test_traqueur(self):
        self.assertGreaterEqual(int(re.search(r"^VERSION_ACTUELLE = (\d+)", SOURCE, re.M).group(1)), 40)
        i, j, k = SOURCE.index("    sortir_du_simulateur()\nexcept"), SOURCE.index("\nune_seule_instance()"), SOURCE.index("\nverifier_mise_a_jour()")
        self.assertTrue(i < j < k, "sortir avant de prendre le verrou")
        b = SOURCE[SOURCE.index("def installer_veilleur"):SOURCE.index("    installer_veilleur()\nexcept")]
        self.assertLess(b.index("if DANS_LE_SIMULATEUR:"), b.index("subprocess.Popen([cible]")); self.assertGreater(b.index("if DANS_LE_SIMULATEUR:"), b.index("inscrire_demarrage_windows"))

    def test_veilleur(self):
        m = VEILLEUR[VEILLEUR.index("def main():"):]; self.assertLess(m.index("acm_sortie.dans_le_simulateur()"), m.index("prendre_verrou(MUTEX_VEILLEUR)"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
