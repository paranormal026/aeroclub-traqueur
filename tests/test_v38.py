# -*- coding: utf-8 -*-
"""Tests de la v38 (python tests/test_v38.py) : mise a jour automatique du traqueur. Faux site local ; le programme remplace TOURNE vraiment."""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, threading, time, unittest  # noqa: E401
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RACINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, RACINE)
import requests  # noqa: E402
import acm_maj as M  # noqa: E402

SOURCE = open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8").read()
PROG = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "PING.EXE")      # petit programme de Windows : il reste ouvert le temps de l'essai


class Faux(BaseHTTPRequestHandler):
    pages, vus = {}, []

    def do_GET(self):
        Faux.vus.append(self.path)
        b = Faux.pages.get(self.path.split("?")[0])
        self.send_response(200 if b is not None else 404); self.send_header("Content-Length", str(len(b or b""))); self.end_headers(); self.wfile.write(b or b"")

    def log_message(self, *a):
        pass


class TestMaj(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = ThreadingHTTPServer(("127.0.0.1", 0), Faux); threading.Thread(target=cls.s.serve_forever, daemon=True).start(); cls.url = "http://127.0.0.1:%d" % cls.s.server_port

    @classmethod
    def tearDownClass(cls):
        cls.s.shutdown(); cls.s.server_close()

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="acm é ' maj "); self.exe = os.path.join(self.d, "traqueur.exe"); shutil.copy(PROG, self.exe)
        self.vieux = open(self.exe, "rb").read(); self.neuf = self.vieux + b"\0" * 1_100_000 + b"v99"; self.msg, self.lances, self.p = [], [], []; Faux.vus = []; self.annonce()
        self.tourne = subprocess.Popen([self.exe, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL); self.p.append(self.tourne)

    def tearDown(self):
        for p in self.p:
            p.kill(); p.wait()
        for _ in range(20):
            shutil.rmtree(self.d, ignore_errors=True)
            if not os.path.exists(self.d):
                break
            time.sleep(.1)

    def annonce(self, version=99, contenu=None, **k):
        c = self.neuf if contenu is None else contenu
        Faux.pages = {"/dist/traqueur.exe": c, "/traqueur_maj.json": json.dumps(dict(dict(version=version, taille=len(self.neuf), sha256=hashlib.sha256(self.neuf).hexdigest(), fichier="dist/traqueur.exe"), **k)).encode()}

    def relance(self, exe):
        p = subprocess.Popen([exe, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL); self.p.append(p); self.lances.append(open(exe, "rb").read()); return p

    def maj(self, relancer=None, **k):
        return M.mettre_a_jour(self.url, 38, self.exe, requests.get, self.msg.append, relancer or self.relance, attente=.3, **k)

    def lu(self):
        return open(self.exe, "rb").read()

    def test_remplace_pendant_que_l_ancien_tourne(self):
        self.assertTrue(self.maj()); self.assertEqual(self.lances, [self.neuf]); self.assertEqual(self.lu(), self.neuf); self.assertIsNone(self.tourne.poll())
        self.assertTrue(os.path.exists(os.path.join(self.d, M.NOM_ANCIEN))); self.tourne.kill(); self.tourne.wait(); time.sleep(.3); M.menage(self.d); self.assertEqual(sorted(os.listdir(self.d)), ["traqueur.exe"])

    def test_deja_a_jour(self):
        for v in (38, 12):
            self.annonce(version=v); self.assertFalse(self.maj())
        self.assertEqual(self.lu(), self.vieux); self.assertNotIn("/dist/traqueur.exe?v=38", Faux.vus)

    def test_fichier_abime_ou_coupe(self):
        for c in (self.neuf[:-10], self.neuf[:-1] + b"x", self.neuf + b"x", b""):
            self.annonce(contenu=c); self.assertFalse(self.maj())
        self.assertEqual(self.lu(), self.vieux); self.assertEqual(self.lances, []); self.assertEqual(sorted(os.listdir(self.d)), ["traqueur.exe"]); self.assertIn("nouvel essai", self.msg[-1])

    def test_annonces_douteuses(self):
        for k in (dict(sha256="0"), dict(taille=5), dict(fichier="../traqueur.exe"), dict(fichier="https://ailleurs/x.exe"), dict(version="abc"), dict(fichier="dist/..exe/..\\x.exe")):
            self.annonce(**k); self.assertFalse(self.maj())
        Faux.pages["/traqueur_maj.json"] = b"<html>erreur</html>"; self.assertFalse(self.maj()); Faux.pages = {}; self.assertFalse(self.maj()); self.assertEqual(self.lu(), self.vieux)

    def test_site_injoignable(self):
        self.assertFalse(M.mettre_a_jour("http://127.0.0.1:9", 38, self.exe, requests.get, self.msg.append)); self.assertEqual(self.lu(), self.vieux)

    def test_nouveau_qui_plante_l_ancien_revient(self):
        rate = lambda e: self.p.append(subprocess.Popen([e, "-parametre-inconnu"], stdout=subprocess.DEVNULL)) or self.p[-1]
        self.assertFalse(M.mettre_a_jour(self.url, 38, self.exe, requests.get, self.msg.append, rate, attente=3)); self.assertEqual(self.lu(), self.vieux); self.assertIn("pas démarré", self.msg[-1])
        n = len(Faux.vus); self.assertFalse(self.maj()); self.assertEqual(Faux.vus[n:], ["/traqueur_maj.json"])                     # pas de nouvel essai avant 24 h
        self.assertTrue(self.maj(maintenant=time.time() + 25 * 3600))
        self.annonce(version=100)

    def test_version_suivante_apres_echec(self):
        M.noter_echec(self.d, 99, "x"); self.assertFalse(self.maj()); self.annonce(version=100); self.assertTrue(self.maj())

    def test_remplacement_refuse(self):
        vrai = os.rename

        def refuse(a, b):
            if a.endswith(M.NOM_NOUVEAU):
                raise OSError("refus")
            return vrai(a, b)
        M._essayer.__defaults__, garde = (2, 0.01), M._essayer.__defaults__; os.rename = refuse
        try:
            self.assertFalse(self.maj())
        finally:
            os.rename = vrai; M._essayer.__defaults__ = garde
        self.assertEqual(self.lu(), self.vieux); self.assertEqual(sorted(os.listdir(self.d)), ["traqueur.exe"])


class TestLanceur(unittest.TestCase):
    def test_prefixe(self):
        sys.path.insert(0, os.path.join(RACINE, "installateur")); import prefixe_exe as P
        vrai = open(PROG, "rb").read(); fin = P.fin_du_programme(vrai); noms = b"_PYI_ARCHIVE_FILE\0_PYI_APPLICATION_HOME_DIR\0_PYI_PARENT_PROCESS_LEVEL\0"
        b = vrai[:fin - len(noms)] + noms + b"archive _PYI_ intacte"; r = P.changer(b)
        self.assertEqual(len(r), len(b)); self.assertNotIn(b"_PYI_", r[:fin]); self.assertTrue(r.endswith(b"archive _PYI_ intacte")); self.assertEqual(P.changer(r), r)
        self.assertRaises(AssertionError, P.changer, vrai)

    def test_environnement(self):
        import acm_robustesse as R
        e = R.environnement_propre({"_PYI_ARCHIVE_FILE": "a", "_PYJ_APPLICATION_HOME_DIR": "b", "X": "1"}, None); self.assertEqual(e, {"X": "1", "PYINSTALLER_RESET_ENVIRONMENT": "1"})


class TestVeilleur(unittest.TestCase):
    def test_lance_le_traqueur_sans_les_variables_du_lanceur(self):
        import acm_veilleur as V
        d = tempfile.mkdtemp(); open(os.path.join(d, "traqueur.exe"), "wb").close(); vus = []; vrai = subprocess.Popen
        os.environ["_PYJ_APPLICATION_HOME_DIR"] = "vieux"; subprocess.Popen = lambda a, **k: vus.append(k)
        try:
            self.assertTrue(V.lancer_traqueur(d))
        finally:
            subprocess.Popen = vrai; del os.environ["_PYJ_APPLICATION_HOME_DIR"]
        self.assertFalse([c for c in vus[0]["env"] if c.startswith(("_PYI_", "_PYJ_"))]); self.assertIn("PATH", {c.upper() for c in vus[0]["env"]})


class TestSource(unittest.TestCase):
    def test_traqueur(self):
        self.assertGreaterEqual(int(re.search(r"^VERSION_ACTUELLE = (\d+)", SOURCE, re.M).group(1)), 38)
        self.assertNotIn("_maj.bat", SOURCE); self.assertLess(SOURCE.index("\nune_seule_instance()"), SOURCE.index("\nverifier_mise_a_jour()"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
