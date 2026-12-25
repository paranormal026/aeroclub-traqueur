# -*- coding: utf-8 -*-
"""Tests de la v37 (python tests/test_v37.py) : avions AeroClubManager choisis par le pilote. Faux site local, petits morceaux.
Rien sans choix ; installation, reprise, pause, changement de modeles, mise a jour non acceptee, retrait, avion pose a la main, ancien
paquet, place insuffisante, zip pieges, simulateur ouvert, desinstallation."""
import ast, hashlib, io, json, os, re, shutil, sys, tempfile, threading, unittest, zipfile  # noqa: E401
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

RACINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, RACINE)
import requests  # noqa: E402
import acm_avions as A  # noqa: E402

BASE = os.environ.get("ACM_TEST_DOSSIER") or os.environ.get("RUNNER_TEMP") or os.path.join(RACINE, "tests", "_essais")
SOURCE = open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8").read()
PAQ = "aeroclubmanager-acm400"
MANIF = '{"title": "x", "total_package_size": "%020d"}' % 5


def morceau(nom, fichiers, paquet=PAQ, extra=None, contenu=None):
    lay = [{"path": p, "size": len(d), "date": 0 if p == "manifest.json" else 133000000000000000} for p, d in fichiers.items()]
    emp = hashlib.sha256(repr(sorted(fichiers.items())).encode()).hexdigest()
    base = "aeroclubmanager-avion-acm400-haute-" + nom
    t = io.BytesIO()
    with zipfile.ZipFile(t, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("%s/acm_piece/%s.json" % (paquet, base), json.dumps({"id": base, "empreinte": emp, "contenu": contenu or lay}))
        for p, d in fichiers.items():
            z.writestr(paquet + "/" + p, d)
        for p, d in (extra or {}).items():
            z.writestr(p, d)
    b = t.getvalue()
    return {"id": base + "-" + emp[:10], "base": base, "empreinte": emp, "sha256": hashlib.sha256(b).hexdigest(), "taille_zip": len(b),
            "taille_installee": sum(e["size"] for e in lay), "fichiers": len(lay) + 1, "_b": b}


COMMUN = {"manifest.json": MANIF.encode(), "CREDITS.txt": b"acm", "SimObjects/Airplanes/ACM_400_180/texture/a.ktx2": os.urandom(3 << 20)}
C1, M100, M140 = morceau("commun-1", COMMUN), morceau("100", {"SimObjects/Airplanes/ACM_400_100/aircraft.cfg": b"cent"}), morceau("140", {"SimObjects/Airplanes/ACM_400_140/aircraft.cfg": b"140"})


class Site:
    def __init__(self):
        self.plan, self.etats, self.liens, self.morceaux, self.couper, self.rev, self.attente = {"autorise": False}, [], [], {}, 0, None, False
        s = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def rep(self, x, code=200):
                b = json.dumps(x).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

            def do_GET(self):
                if self.path.startswith("/api_efb.php"):
                    return self.rep(dict(s.plan, status="success"))
                b = s.morceaux[self.path.strip("/")]["_b"]
                deb = int(re.match(r"bytes=(\d+)-", self.headers.get("Range") or "bytes=0-").group(1))
                self.send_response(206 if deb else 200)
                if deb:
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (deb, len(b) - 1, len(b))); s.reprises = deb
                self.send_header("Content-Length", str(len(b) - deb)); self.end_headers()
                if s.couper:
                    s.couper -= 1
                    self.wfile.write(b[deb:deb + (1 << 20) + 5]); self.wfile.flush(); self.connection.close(); return
                self.wfile.write(b[deb:])

            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if d["action"] == "avions_etat":
                    s.etats.append(d["etat"]); return self.rep({"status": "success", "rev": s.plan.get("rev", 0) if s.rev is None else s.rev})
                if s.attente:
                    return self.rep({"status": "error", "attente": 300}, 503)
                s.liens.append(d["morceau"]); m = s.morceaux[d["morceau"]]
                self.rep({"status": "success", "url": s.url + "/" + d["morceau"], "sha256": m["sha256"], "taille": m["taille_zip"]})
        self.h = ThreadingHTTPServer(("127.0.0.1", 0), H); self.h.handle_error = lambda *a: None
        self.url = "http://127.0.0.1:%d" % self.h.server_port
        threading.Thread(target=self.h.serve_forever, daemon=True).start()

    def choisir(self, morceaux, modeles, version=1, rev=1, **k):
        self.morceaux.update({m["id"]: m for m in morceaux})
        self.plan = {"autorise": True, "rev": rev, "pause": k.pop("pause", False), "inconnus": [], "marge_go": 0.001, "garder": [dict(
            {"avion": "acm400", "nom": "ACM 400", "paquet": PAQ, "version": version, "qualite": "haute", "modeles": modeles, "gel": False,
             "morceaux": [{c: v for c, v in m.items() if c != "_b"} for m in morceaux]}, **k)]}


class Base(unittest.TestCase):
    def setUp(self):
        os.makedirs(BASE, exist_ok=True)
        self.d = tempfile.mkdtemp(dir=BASE); self.com = os.path.join(self.d, "Packages", "Community"); os.makedirs(self.com)
        self.app = os.path.join(self.d, "app"); os.makedirs(self.app); os.makedirs(os.path.join(self.com, "autre-addon"))
        self.s, self.t, self.ouvert, self.libre, self.msg = Site(), [1e9], False, 1 << 40, []
        self.a = self.neuf()

    def neuf(self, **k):
        return A.Avions(self.s.url, "cle", requests, self.msg.append, lambda: self.ouvert, lambda: self.com, self.app, version_traqueur=37,
                        horloge=lambda: self.t[0], disque=lambda c: SimpleNamespace(free=self.libre, total=1 << 41), racine_secours=os.path.join(self.d, "avions"), **k)

    def tearDown(self):
        self.s.h.shutdown(); self.s.h.server_close(); shutil.rmtree(self.d, ignore_errors=True)
        self.assertFalse(os.path.exists(self.d))

    def tour(self):
        self.t[0] += 4000
        return self.a.cycle()

    def p(self, *x):
        return os.path.join(self.com, PAQ, *x)

    def racine(self, *x):
        return os.path.join(self.d, "Packages", A.NOM_RACINE, *x)

    def installe(self, morceaux=(C1, M100), modeles=("100", "180"), **k):
        self.s.choisir(list(morceaux), list(modeles), **k); self.assertEqual(self.tour(), "applique", self.a.erreurs)


class TestChoix(Base):
    def test_rien_sans_choix(self):
        self.assertEqual(self.tour(), "non_autorise")
        self.s.plan = {"autorise": True, "rev": 0, "garder": [], "inconnus": []}
        self.assertEqual(self.tour(), "rien")
        self.assertEqual(self.s.liens, []); self.assertEqual(os.listdir(self.com), ["autre-addon"]); self.assertFalse(os.path.exists(self.racine()))
        self.assertEqual(self.s.etats[-1]["avions"], {})

    def test_installation(self):
        self.installe()
        lay = json.load(open(self.p("layout.json"), encoding="utf-8"))["content"]
        self.assertEqual(sorted(e["path"] for e in lay), sorted([p for p in COMMUN if p != "manifest.json"] + ["SimObjects/Airplanes/ACM_400_100/aircraft.cfg"]))
        self.assertIn("%020d" % sum(e["size"] for e in lay), open(self.p("manifest.json")).read())
        json.load(open(self.p("manifest.json")))
        self.assertEqual(open(self.p("SimObjects", "Airplanes", "ACM_400_180", "texture", "a.ktx2"), "rb").read(), COMMUN["SimObjects/Airplanes/ACM_400_180/texture/a.ktx2"])
        e = self.s.etats[-1]["avions"]["acm400"]
        self.assertEqual((e["main"], e["version"], e["qualite"], e["modeles"]), (False, 1, "haute", ["100", "180"]))
        for x in A.SOUS:
            self.assertEqual(os.listdir(self.racine(x)), [])
        n = len(self.s.liens); self.assertEqual(self.tour(), "rien"); self.assertEqual(len(self.s.liens), n)

    def test_changer_de_modeles(self):
        self.installe(); self.s.liens.clear()
        self.installe((C1, M140), ("140", "180"), rev=2)
        self.assertEqual(self.s.liens, [M140["id"]])       # seul le morceau qui manque
        self.assertFalse(os.path.exists(self.p("SimObjects", "Airplanes", "ACM_400_100"))); self.assertTrue(os.path.exists(self.p("SimObjects", "Airplanes", "ACM_400_140", "aircraft.cfg")))
        self.assertNotIn("ACM_400_100", open(self.p("layout.json")).read())

    def test_mise_a_jour(self):
        self.installe(); self.s.liens.clear()
        n = morceau("100", {"SimObjects/Airplanes/ACM_400_100/aircraft.cfg": b"cent v2"})
        self.s.choisir([C1, n], ["100", "180"], version=2, rev=1, gel=True); self.assertEqual(self.tour(), "rien"); self.assertEqual(self.s.liens, [])
        self.installe((C1, n), version=2, rev=2); self.assertEqual(self.s.liens, [n["id"]])
        self.assertEqual(open(self.p("SimObjects", "Airplanes", "ACM_400_100", "aircraft.cfg"), "rb").read(), b"cent v2")

    def test_retrait(self):
        self.installe()
        self.s.plan = {"autorise": True, "rev": 2, "garder": [], "inconnus": ["acm400"]}; self.tour(); self.assertTrue(os.path.isdir(self.p()))   # catalogue absent
        self.s.plan = {"autorise": True, "rev": 2, "garder": [{"avion": "acm400", "paquet": PAQ}], "inconnus": []}; self.tour(); self.assertTrue(os.path.isdir(self.p()))
        self.s.plan = {"autorise": False}; self.tour(); self.assertTrue(os.path.isdir(self.p()))
        self.s.plan = {"autorise": True, "rev": 3, "garder": [], "inconnus": []}; self.ouvert = True; self.tour(); self.assertTrue(os.path.isdir(self.p()))
        self.ouvert = False; self.assertEqual(self.tour(), "applique")
        self.assertEqual(os.listdir(self.com), ["autre-addon"]); self.assertEqual(os.listdir(self.racine("poubelle")), []); self.assertEqual(self.s.etats[-1]["avions"], {})

    def test_pose_a_la_main(self):
        os.makedirs(self.p()); open(self.p("manifest.json"), "w").write("main")
        self.s.choisir([C1], ["180"]); self.tour()
        self.assertEqual(open(self.p("manifest.json")).read(), "main"); self.assertEqual(self.s.liens, []); self.assertTrue(self.s.etats[-1]["avions"]["acm400"]["main"])
        self.s.plan = {"autorise": True, "rev": 2, "garder": [], "inconnus": []}; self.tour(); self.assertTrue(os.path.isfile(self.p("manifest.json")))

    def test_ancien_paquet_du_traqueur(self):
        os.makedirs(self.p()); open(self.p("manifest.json"), "w").write("{}"); self.a = self.neuf(anciens=[self.com])
        self.s.plan = {"autorise": True, "rev": 0, "garder": [], "inconnus": []}; self.tour(); self.assertTrue(os.path.isdir(self.p())); self.assertEqual(self.s.etats[-1]["avions"], {})
        self.installe(); self.assertTrue(os.path.isfile(self.p(A.REPERE)))


class TestIncidents(Base):
    def test_coupure_reseau(self):
        self.s.couper = 2; self.installe(); self.assertGreater(self.s.reprises, 1 << 20)

    def test_simulateur_ouvert_puis_reprise(self):
        self.s.choisir([M100, C1], ["100", "180"]); self.ouvert = True; self.tour(); self.assertEqual(self.s.liens, [])
        self.ouvert = False; vrai = self.a.extraire_morceau

        def ouvre(*x):
            vrai(*x); self.ouvert = True; self.t[0] += 10
        self.a.extraire_morceau = ouvre; self.assertEqual(self.tour(), "suspendu"); self.assertFalse(os.path.exists(self.p()))
        self.ouvert = False; self.a = self.neuf(); self.s.liens.clear(); self.assertEqual(self.tour(), "applique"); self.assertEqual(self.s.liens, [C1["id"]])

    def test_pause_pendant_le_telechargement(self):
        self.s.choisir([C1], ["180"]); self.s.rev = 2; self.assertEqual(self.tour(), "suspendu"); self.assertFalse(os.path.exists(self.p()))
        self.s.rev = None; self.s.choisir([C1], ["180"], rev=2, pause=True); self.assertEqual(self.tour(), "rien")
        self.s.choisir([C1], ["180"], rev=3); self.assertEqual(self.tour(), "applique")

    def test_place(self):
        self.libre = 2 << 20; self.s.choisir([C1], ["180"]); self.assertEqual(self.tour(), "echec"); self.assertEqual(self.s.liens, [])
        self.assertIn("Pas assez de place", self.s.etats[-1]["erreurs"]["acm400"]); self.libre = 1 << 40; self.assertEqual(self.tour(), "applique"); self.assertEqual(self.s.etats[-1]["erreurs"], {})

    def test_file_d_attente(self):
        self.s.attente = True; self.s.choisir([C1], ["180"]); self.assertEqual(self.tour(), "echec"); self.assertIn("Votre tour", self.a.action)

    def test_zip_pieges(self):
        for m in (morceau("x", {"a.txt": b"a"}, extra={PAQ + "/../../evade.txt": b"x"}), morceau("x", {"a.txt": b"a"}, extra={PAQ + "/plus.txt": b"x"}),
                  morceau("x", {"a.txt": b"a"}, contenu=[{"path": "a.txt", "size": 99, "date": 0}]), morceau("x", {"a.txt": b"a"}, paquet="autre-addon")):
            self.s.choisir([C1, m], ["180"]); self.assertEqual(self.tour(), "echec"); self.assertFalse(os.path.exists(self.p()))
        faux = dict(M100, sha256="0" * 64); self.s.choisir([C1, faux], ["100"]); self.assertEqual(self.tour(), "echec")
        self.assertFalse(any("evade" in f for _d, _s, fs in os.walk(self.d) for f in fs)); self.assertEqual(os.listdir(self.com), ["autre-addon"])

    def test_echec_garde_l_avion_qui_marche(self):
        self.installe(); vrai = os.rename

        def casse(a, b):
            if os.path.basename(os.path.dirname(a)) == "assemblage":
                raise OSError("refus")
            return vrai(a, b)
        self.a.copie_sure = lambda *x: (_ for _ in ()).throw(OSError("refus")); os.rename = casse
        try:
            self.s.choisir([C1, M140], ["140", "180"], rev=2); self.assertEqual(self.tour(), "echec")
        finally:
            os.rename = vrai
        self.assertTrue(os.path.isfile(self.p("SimObjects", "Airplanes", "ACM_400_100", "aircraft.cfg")))
        self.a = self.neuf(); self.assertEqual(self.tour(), "applique")

    def test_fichier_abime_chez_le_pilote(self):
        self.installe(); open(self.p("SimObjects", "Airplanes", "ACM_400_180", "texture", "a.ktx2"), "wb").write(b"x"); self.s.liens.clear()
        self.installe((C1, M140), ("140", "180"), rev=2); self.assertEqual(sorted(self.s.liens), sorted([C1["id"], M140["id"]]))

    def test_desinstallation(self):
        self.installe(); os.makedirs(os.path.join(self.com, "aeroclubmanager-acmpendulaire"))       # pose a la main : reste
        A.desinstaller(self.app, self.msg.append)
        self.assertEqual(sorted(os.listdir(self.com)), ["aeroclubmanager-acmpendulaire", "autre-addon"]); self.assertFalse(os.path.exists(self.racine()))


class TestSource(unittest.TestCase):
    def test_traqueur(self):
        ast.parse(SOURCE)
        self.assertGreaterEqual(int(re.search(r"^VERSION_ACTUELLE = (\d+)", SOURCE, re.M).group(1)), 37)
        self.assertNotIn("installer_avions_acm", SOURCE); self.assertNotIn('"name": "acm400"', SOURCE)      # plus d'installation d'office
        self.assertIn("AVIONS.demarrer()", SOURCE)


if __name__ == "__main__":
    unittest.main(verbosity=1)
