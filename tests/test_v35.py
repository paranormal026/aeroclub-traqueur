# -*- coding: utf-8 -*-
"""Tests de la v35 (python tests/test_v35.py) : paquet des personnages en parties de moins de 1 Go, avec un vrai petit serveur."""
import functools
import hashlib
import http.server
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import types
import unittest
import urllib.parse
import zipfile

import requests

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.join(ICI, "..")
sys.path.insert(0, RACINE)
import acm_paquet as P  # noqa: E402

SOURCE = open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8").read()
PAQ = "aeroclubmanager-persos"


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="acm_v35_")
        self.site = os.path.join(self.d, "site")
        self.com = os.path.join(self.d, "Community")
        os.makedirs(self.site); os.makedirs(self.com)
        gros = os.urandom(3 * P.MO)
        self.attendu = {"manifest.json": b'{"package_version": "9.9.9"}', "layout.json": b"{}", "a/b/un.bin": gros, "a/c/deux.bin": gros, "x.cfg": b"x"}
        lots = [{"manifest.json", "a/b/un.bin"}, {"layout.json", "x.cfg"}]
        self.parties = []
        for n, lot in enumerate(lots, 1):
            f = os.path.join(self.site, "p%d.zip" % n)
            with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
                for k in sorted(lot):
                    z.writestr(PAQ + "/" + k, self.attendu[k])
                if n == 2:
                    z.writestr("../dehors.txt", "x")
                    z.writestr("autre/x.txt", "x")
                    z.writestr(P.COPIES, json.dumps([[PAQ + "/a/b/un.bin", [PAQ + "/a/c/deux.bin"]]]))
            b = open(f, "rb").read()
            self.parties.append({"fichier": "p%d.zip" % n, "taille": len(b), "sha256": sha(b)})
        self.details = {"version": "9.9.9", "fichiers": 5, "octets": sum(map(len, self.attendu.values())), "parties": self.parties}
        moi = self
        self.demandes, self.couper, self.abimer = [], set(), set()

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query))
                if u.path == "/api_efb.php" and q["action"] == "package_info":
                    b = json.dumps({"version": "9.9.9", "parties": moi.details}).encode()
                    self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
                if u.path == "/api_efb.php":
                    self.send_response(302); self.send_header("Location", "/p%s.zip" % q["partie"]); self.send_header("Content-Length", "0"); self.end_headers(); return
                n = int(u.path[2]); moi.demandes.append(n)
                b = open(os.path.join(moi.site, u.path[1:]), "rb").read()
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers()
                if n in moi.couper:
                    moi.couper.discard(n); self.wfile.write(b[:len(b) // 2]); return
                if n in moi.abimer:
                    b = b[:-1] + bytes([b[-1] ^ 1])
                self.wfile.write(b)
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.srv.server_port

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); shutil.rmtree(self.d, ignore_errors=True)

    def recevoir(self, **k):
        return P.telecharger(requests, self.url + "/api_efb.php", {"action": "package", "name": "persos"}, self.parties,
                             os.path.join(self.d, "tel"), dire=lambda *_: None, **k)

    def contenu(self, racine):
        return {os.path.relpath(os.path.join(r, f), racine).replace(os.sep, "/"): open(os.path.join(r, f), "rb").read() for r, _, fs in os.walk(racine) for f in fs}


class TestModule(Base):
    def test_complet_et_copies(self):
        t = os.path.join(self.d, "ext"); r = P.assembler(self.recevoir(), t, PAQ, self.details)
        self.assertEqual(self.contenu(r), self.attendu)
        self.assertEqual(os.listdir(t), [PAQ])
        self.assertFalse(os.path.exists(os.path.join(self.d, "dehors.txt")))

    def test_coupure_et_parties_gardees(self):
        self.couper = {2}; self.recevoir(); self.assertEqual(self.demandes, [1, 2, 2])
        self.demandes.clear(); self.recevoir(); self.assertEqual(self.demandes, [])

    def test_partie_abimee(self):
        self.abimer = {2}
        with self.assertRaises(OSError):
            self.recevoir()
        self.assertEqual(self.demandes, [1, 2, 2, 2])
        self.abimer = set(); self.demandes.clear(); self.recevoir(); self.assertEqual(self.demandes, [2])

    def test_simulateur_ouvert(self):
        with self.assertRaises(P.SimulateurOuvert):
            self.recevoir(ouvert=lambda: True)

    def test_ancienne_partie_effacee(self):
        t = os.path.join(self.d, "tel"); os.makedirs(t); v = os.path.join(t, "partie-1-" + "0" * 16 + ".zip"); a = os.path.join(t, "autre.txt")
        open(v, "w").close(); open(a, "w").close(); self.recevoir()
        self.assertFalse(os.path.exists(v)); self.assertTrue(os.path.exists(a))

    def test_incomplet_refuse(self):
        with self.assertRaises(OSError):
            P.assembler(self.recevoir(), os.path.join(self.d, "e"), PAQ, dict(self.details, fichiers=6))

    def test_annonce(self):
        self.assertEqual(P.parties_valides({"parties": self.details}, "9.9.9"), self.parties)
        for i in ({}, None, {"parties": None}, {"parties": dict(self.details, version="1")}, {"parties": dict(self.details, parties=[{"sha256": "x", "taille": 1}])}):
            self.assertEqual(P.parties_valides(i, "9.9.9"), [])

    def test_place(self):
        with self.assertRaises(OSError):
            P.verifier_place(self.d, 10 ** 18, "ici")


class TestInstallateur(Base):
    """La vraie fonction installer_personnages de traqueur.py, executee contre le petit serveur."""
    def lancer(self, ouvert=lambda: False):
        code = re.search(r"\ndef installer_personnages\(\):\n.*?\n\n\n(?=lancer_installation)", SOURCE, re.S).group(0)
        self.cfg, self.reports = {}, []

        def reporter(*a):
            if not ouvert():
                return False
            self.reports.append(a); return True
        faux_sys = types.SimpleNamespace(frozen=True)
        g = dict(sys=faux_sys, os=os, json=json, requests=requests, acm_paquet=P, BASE_URL=self.url, API_TOKEN="essai", DOSSIER_TRAQUEUR=self.d,
                 NOM_PAQUET_PERSOS=PAQ, charger_config=lambda: self.cfg, sauver_config=lambda c: None, dossiers_msfs=lambda c: ["m"],
                 dossier_community=lambda d: self.com, community_introuvable=lambda d: False, msfs_ouvert=ouvert,
                 reporter_si_msfs_ouvert=reporter, message_attente=lambda *a: "", regenerer_layout=lambda c: None, print=lambda *a: None)
        exec(code, g)
        return g["installer_personnages"]()

    def test_installe_et_remplace(self):
        c = os.path.join(self.com, PAQ); os.makedirs(c); open(os.path.join(c, "vieux.txt"), "w").close()
        self.lancer()
        self.assertEqual(self.contenu(c), self.attendu)
        self.assertFalse(os.path.exists(os.path.join(self.d, "telechargements_paquets")))
        self.demandes.clear(); self.lancer(); self.assertEqual(self.demandes, [])   # deja a jour

    def test_panne_garde_ancien(self):
        c = os.path.join(self.com, PAQ); os.makedirs(c); open(os.path.join(c, "vieux.txt"), "w").close(); self.abimer = {1}
        with self.assertRaises(OSError):
            self.lancer()
        self.assertEqual(os.listdir(c), ["vieux.txt"])

    def test_simulateur_demarre_pendant(self):
        etat = [0]

        def ouvert():
            etat[0] += 1
            return etat[0] > 2
        self.lancer(ouvert); self.assertEqual(os.listdir(self.com), []); self.assertTrue(self.reports)

    def test_version(self):
        self.assertGreaterEqual(int(re.search(r"^VERSION_ACTUELLE = (\d+)", SOURCE, re.M).group(1)), 35)


if __name__ == "__main__":
    unittest.main(verbosity=2)
