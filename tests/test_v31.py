# -*- coding: utf-8 -*-
"""Tests de la v31 du traqueur (GitHub Actions : python tests/test_v31.py, windows-latest ; en local, dossier de travail
choisi par ACM_TEST_DOSSIER, jamais TEMP si cette variable est donnee).
Decors par secteurs (scene fixe) choisis dans la tablette, installes par acm_secteurs.py, avec un faux site sur 127.0.0.1
(plan, lien temporaire, zips servis avec Range, etat) et un faux dossier Community :
 1. premiere installation : bibliotheque de modeles d'abord, puis les secteurs ; empreinte verifiee ; dates des fichiers
    remises d'apres layout.json ; zip efface apres installation ; etat renvoye (installes, rev_appliquee, place libre) ;
 2. reprise apres coupure : le second essai demande la suite (Range) et l'empreinte est juste ;
 3. empreinte fausse : rien dans Community, fichier efface ;
 4. simulateur ouvert : rien n'est fait ; ouvert pendant le telechargement : arret, .part garde, rien d'installe ;
 5. secteur decoche : range (pas efface), recoche : remis sans telechargement ; 14 jours apres : efface ;
    « Liberer la place » : ranges effaces ; un paquet pose a la main n'est jamais efface ;
 6. paquet pose a la main : non choisi, jamais touche ; choisi, mis de cote dans _a_la_main et remplace ;
 7. marge disque : pas assez de place -> rien telecharge, message clair ; les ranges servent d'abord ;
 8. zip piege (chemin qui sort du paquet) : refuse ;
 9. mise a jour v1 -> v2 : ancienne version rangee ;
10. file d'attente du site (503 + Retry-After), compte sans les decors ;
11. desinstalleur ; 12. integration dans traqueur.py (fil a part, version 31, exe seulement).
"""
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.join(ICI, "..")
sys.path.insert(0, RACINE)
import requests  # noqa: E402
import acm_secteurs as S  # noqa: E402
import acm_installation as ai  # noqa: E402

with open(os.path.join(RACINE, "traqueur.py"), encoding="utf-8") as f:
    SOURCE = f.read()

CLE = "c" * 40
EPOQUE = 116444736000000000
DATE_1 = EPOQUE + 1700000000 * 10 ** 7     # 14/11/2023
DATE_2 = EPOQUE + 1710000000 * 10 ** 7
Usage = namedtuple("Usage", "total used free")
BASE_TRAVAIL = os.environ.get("ACM_TEST_DOSSIER") or None


def ecrire(f, texte):
    with open(f, "w", encoding="utf-8") as h:
        h.write(texte)


def dossier_travail():
    if BASE_TRAVAIL:
        os.makedirs(BASE_TRAVAIL, exist_ok=True)
    return tempfile.mkdtemp(prefix="v31_", dir=BASE_TRAVAIL)


def faire_paquet(paquet, version, code=None, modeles=False, taille_bgl=300000, date=DATE_1, piege=False, sans_mention=False):
    """Zip d'un paquet comme ceux de secteurs_fabriquer.py (repere, mentions, layout avec dates, manifest)."""
    fichiers = {}
    if modeles:
        fichiers["acm_version_modeles.txt"] = str(version).encode()
        fichiers["scenery/global/scenery/acm-scene-modeles-v%d.bgl" % version] = os.urandom(taille_bgl)
    else:
        fichiers["scenery/aeroclubmanager/%s/objets_0001.bgl" % code] = os.urandom(taille_bgl)
        fichiers["scenery/aeroclubmanager/%s/objets_0002.bgl" % code] = os.urandom(taille_bgl // 3)
        fichiers["scenery/world/scenery/bglIndex.bout"] = os.urandom(512)
        if not sans_mention:
            fichiers["MENTIONS_OSM.txt"] = b"Positions derivees d'OpenStreetMap, (c) contributeurs OpenStreetMap, licence ODbL. Enedis."
        fichiers["acm_secteur.json"] = json.dumps({"paquet": paquet, "code": code, "version": version, "modeles_min": 4}).encode()
    lay = {"content": [{"path": p, "size": len(b), "date": date} for p, b in sorted(fichiers.items())]}
    man = {"content_type": "SCENERY", "title": paquet, "package_version": "1.0.%d" % version}
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        for p, b in sorted(fichiers.items()):
            z.writestr(paquet + "/" + p, b)
        z.writestr(paquet + "/layout.json", json.dumps(lay))
        z.writestr(paquet + "/manifest.json", json.dumps(man))
        if piege:
            z.writestr(paquet + "/../dehors.txt", b"x")
    octets = tampon.getvalue()
    return {"paquet": paquet, "version": version, "zip": octets, "sha256": hashlib.sha256(octets).hexdigest(), "taille_zip": len(octets),
            "taille_installee": sum(len(b) for b in fichiers.values()) + 4096, "fichiers": len(fichiers) + 2, "code": code}


class FauxSite:
    def __init__(self):
        self.paquets = {}          # (paquet, version) -> faire_paquet(...)
        self.plan = {"garder": [], "inconnus": [], "rev": 1, "liberer_rev": 0}
        self.autorise = True
        self.etats = []
        self.liens = []
        self.dl = []               # (paquet, version, range)
        self.couper_une_fois = set()
        self.corrompre = set()
        self.attente = False
        site = self

        class Gestion(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def repondre(self, code, d, entetes=None):
                b = json.dumps(d).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                for k, v in (entetes or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                from urllib.parse import urlparse, parse_qs
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path.endswith("/api_efb.php"):
                    if q.get("api_token", [""])[0] != CLE:
                        return self.repondre(401, {"status": "error"})
                    if q.get("action", [""])[0] == "secteurs_plan":
                        return self.repondre(200, site.vue_plan())
                    return self.repondre(400, {"status": "error", "message": "Action inconnue"})
                m = re.match(r"^/dl/([0-9a-f]{8})/(.+)-v(\d+)\.zip$", u.path)
                if not m or m.group(1) not in site.jetons:
                    return self.repondre(404, {"status": "error"})
                cle = (m.group(2), int(m.group(3)))
                p = site.paquets.get(cle)
                if not p:
                    return self.repondre(404, {"status": "error"})
                octets = p["zip"]
                if cle in site.corrompre:
                    octets = octets[:-10] + b"0123456789"
                rg = self.headers.get("Range")
                site.dl.append((cle[0], cle[1], rg))
                deb = 0
                if rg:
                    deb = int(re.match(r"bytes=(\d+)-", rg).group(1))
                    if deb >= len(octets):
                        self.send_response(416)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (deb, len(octets) - 1, len(octets)))
                else:
                    self.send_response(200)
                corps = octets[deb:]
                self.send_header("Content-Length", str(len(corps)))
                self.send_header("Content-Type", "application/zip")
                self.end_headers()
                if cle in site.couper_une_fois:
                    site.couper_une_fois.discard(cle)
                    self.wfile.write(corps[: len(corps) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    try:
                        self.connection.shutdown(2)
                    except Exception:
                        pass
                    return
                self.wfile.write(corps)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n).decode() or "{}")
                if d.get("api_token") != CLE:
                    return self.repondre(401, {"status": "error"})
                if not site.autorise:
                    return self.repondre(403, {"status": "error", "message": "Décors indisponibles pour ce compte."})
                if d.get("action") == "secteurs_etat":
                    site.etats.append(d["etat"])
                    return self.repondre(200, {"status": "success", "rev": site.plan["rev"]})
                if d.get("action") == "secteurs_lien":
                    if site.attente:
                        return self.repondre(503, {"status": "error", "message": "Beaucoup de téléchargements", "attente": 300}, {"Retry-After": "300"})
                    cle = (d.get("paquet"), int(d.get("version") or 0))
                    p = site.paquets.get(cle)
                    if not p:
                        return self.repondre(404, {"status": "error", "message": "Version indisponible", "replan": 1})
                    site.liens.append(cle)
                    j = "%08x" % len(site.liens)
                    site.jetons.add(j)
                    sha = p["sha256"]
                    return self.repondre(200, {"status": "success", "url": "%s/dl/%s/%s-v%d.zip" % (site.adresse, j, cle[0], cle[1]),
                                               "sha256": sha, "taille": p["taille_zip"], "paquet": cle[0], "version": cle[1]})
                return self.repondre(400, {"status": "error"})

        self.jetons = set()
        class Serveur(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *a):   # connexion coupee expres (essai de reprise) : pas de trace
                pass
        self.serveur = Serveur(("127.0.0.1", 0), Gestion)
        self.adresse = "http://127.0.0.1:%d" % self.serveur.server_address[1]
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()

    def ajouter(self, p):
        self.paquets[(p["paquet"], p["version"])] = p
        return p

    def choisir(self, *paquets, liberer=False):
        self.plan["garder"] = [{"code": p["code"], "nom": "Secteur " + p["code"], "paquet": p["paquet"], "version": p["version"], "sha256": p["sha256"],
                                "taille_zip": p["taille_zip"], "taille_installee": p["taille_installee"], "fichiers": p["fichiers"], "modeles_min": 4}
                               for p in paquets]
        self.plan["rev"] += 1
        if liberer:
            self.plan["liberer_rev"] += 1

    def vue_plan(self):
        if not self.autorise:
            return {"status": "success", "autorise": False}
        m = self.modeles
        return dict(self.plan, status="success", autorise=True, prefixe=S.PREFIXE, marge_go=20, rangement_jours=14,
                    modeles={"paquet": m["paquet"], "version": m["version"], "sha256": m["sha256"], "taille_zip": m["taille_zip"],
                             "taille_installee": m["taille_installee"], "fichiers": m["fichiers"]} if m else None)

    def fermer(self):
        self.serveur.shutdown()
        self.serveur.server_close()


class Horloge:
    def __init__(self):
        self.decalage = 0.0

    def __call__(self):
        return time.time() + self.decalage


class Base(unittest.TestCase):
    def setUp(self):
        self.dossier = dossier_travail()
        self.com = os.path.join(self.dossier, "Packages", "Community")
        os.makedirs(self.com)
        self.app = os.path.join(self.dossier, "traqueur")
        os.makedirs(self.app)
        self.site = FauxSite()
        self.site.modeles = self.site.ajouter(faire_paquet(S.PAQUET_MODELES, 4, modeles=True))
        self.s05 = self.site.ajouter(faire_paquet("aeroclubmanager-scene-05-hautes-alpes", 1, code="05"))
        self.s04 = self.site.ajouter(faire_paquet("aeroclubmanager-scene-04-alpes-de-haute-provence", 1, code="04"))
        self.ouvert = False
        self.libre = 500 * S.GO
        self.journal = []
        self.horloge = Horloge()
        self.g = S.Secteurs(self.site.adresse, CLE, requests, self.journal.append, lambda: self.ouvert, lambda: self.com, self.app,
                            version_traqueur=31, horloge=self.horloge, disque=lambda p: Usage(1000 * S.GO, 0, self.libre),
                            racine_secours=os.path.join(self.dossier, "secours"))
        self.racine = os.path.join(self.dossier, "Packages", S.NOM_RACINE)

    def tearDown(self):
        self.g.arret.set()
        self.site.fermer()
        shutil.rmtree(self.dossier, ignore_errors=True)

    def appliquer(self):
        plan = self.g.lire_plan()
        self.assertTrue(plan and plan.get("autorise"), plan)
        return self.g.appliquer(plan)

    def installe(self, p):
        d = os.path.join(self.com, p["paquet"])
        return S.lire_paquet(d) if os.path.isdir(d) else None


class TestInstallation(Base):
    def test_premiere_installation(self):
        self.site.choisir(self.s05, self.s04)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        # bibliotheque d'abord, puis les secteurs dans l'ordre du choix
        self.assertEqual([c[0] for c in self.site.liens], [S.PAQUET_MODELES, self.s05["paquet"], self.s04["paquet"]])
        for p in (self.site.modeles, self.s05, self.s04):
            i = self.installe(p)
            self.assertTrue(i and i["complet"] and i["version"] == p["version"], p["paquet"])
            S.controler_paquet(os.path.join(self.com, p["paquet"]))
        # dates des fichiers = layout.json (l'index des BGL les contient)
        bgl = os.path.join(self.com, self.s05["paquet"], "scenery", "aeroclubmanager", "05", "objets_0001.bgl")
        self.assertAlmostEqual(os.path.getmtime(bgl), (DATE_1 - EPOQUE) / 1e7, delta=1)
        self.assertTrue(os.path.isfile(os.path.join(self.com, self.s05["paquet"], "MENTIONS_OSM.txt")))
        # zips et extraction effaces ; dossier de travail a cote de Community
        tel = os.path.join(self.racine, "telechargements")
        self.assertEqual([n for n in os.listdir(tel)], [])
        # etat renvoye
        self.g.rapport(force=True)
        e = self.site.etats[-1]
        self.assertEqual(e["version_traqueur"], 31)
        self.assertEqual(e["rev_appliquee"], self.site.plan["rev"])
        self.assertEqual(e["disque"]["libre"], 500 * S.GO)
        self.assertEqual(e["disque"]["marge"], 20 * S.GO)
        codes = sorted((i["paquet"], i["code"], i["version"], i["gere"]) for i in e["installes"])
        self.assertIn((self.s05["paquet"], "05", 1, True), codes)
        self.assertIn((S.PAQUET_MODELES, None, 4, True), codes)
        self.assertIsNone(e["progres"])
        self.assertEqual(e["erreurs"], [])
        # rien a refaire
        self.assertEqual(self.g.travail(self.g.plan, self.com, self.g.etat()), [])

    def test_reprise_apres_coupure(self):
        self.s05 = self.site.ajouter(faire_paquet(self.s05["paquet"], 1, code="05", taille_bgl=5 * S.MO))   # plusieurs blocs de 1 Mo
        self.site.couper_une_fois.add((self.s05["paquet"], 1))
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        essais = [d for d in self.site.dl if d[0] == self.s05["paquet"]]
        self.assertEqual(len(essais), 2, essais)
        self.assertIsNone(essais[0][2])
        self.assertTrue(essais[1][2] and essais[1][2].startswith("bytes=") and essais[1][2] != "bytes=0-", essais)
        self.assertTrue(self.installe(self.s05)["complet"])

    def test_empreinte_fausse(self):
        self.site.corrompre.add((self.s05["paquet"], 1))
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), False)
        self.assertIsNone(self.installe(self.s05))
        self.assertTrue(any("empreinte fausse" in x for x in self.g.erreurs), self.g.erreurs)
        tel = os.path.join(self.racine, "telechargements")
        self.assertFalse([n for n in os.listdir(tel) if n.startswith(self.s05["paquet"])])

    def test_simulateur_ouvert(self):
        self.site.choisir(self.s05)
        self.ouvert = True
        self.assertIsNone(self.appliquer())
        self.assertEqual(self.site.liens, [])
        self.assertEqual(os.listdir(self.com), [])
        # cycle : etat renvoye quand meme, avec l'action a faire a la fermeture
        self.g._prochain_plan = 0
        self.g.cycle()
        e = self.site.etats[-1]
        self.assertTrue(e["msfs_ouvert"])
        self.assertIn("fermeture", e["action"])

    def test_simulateur_ouvert_pendant_le_telechargement(self):
        gros = self.site.ajouter(faire_paquet("aeroclubmanager-scene-13-bouches-du-rhone", 1, code="13", taille_bgl=6 * S.MO))
        self.site.choisir(gros)
        ancien = S.VERIF_SIMU_S
        S.VERIF_SIMU_S = 0
        part = os.path.join(self.racine, "telechargements", gros["paquet"] + "-v1.zip.part")

        def ouvert():   # ferme au debut, ouvert des que le telechargement a commence
            return os.path.isfile(part) and os.path.getsize(part) > 0
        self.g.msfs_ouvert_fn = ouvert
        try:
            self.assertIsNone(self.appliquer())
        finally:
            S.VERIF_SIMU_S = ancien
        self.assertIsNone(self.installe(gros))
        self.assertTrue(os.path.isfile(part))
        self.assertLess(os.path.getsize(part), gros["taille_zip"])
        # simulateur ferme : reprise depuis le .part
        self.g.msfs_ouvert_fn = lambda: False
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        reprises = [d for d in self.site.dl if d[0] == gros["paquet"] and d[2]]
        self.assertTrue(reprises, self.site.dl)
        self.assertTrue(self.installe(gros)["complet"])


class TestRangement(Base):
    def test_decoche_range_puis_remis_puis_efface(self):
        self.site.choisir(self.s05, self.s04)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertIsNone(self.installe(self.s04))
        rg = self.g.ranges(self.racine)
        self.assertEqual([(r["paquet"], r["version"]) for r in rg], [(self.s04["paquet"], 1)])
        self.g.rapport(force=True)
        self.assertEqual([r["paquet"] for r in self.site.etats[-1]["ranges"]], [self.s04["paquet"]])
        # recoche : remis sans telechargement
        n = len(self.site.liens)
        self.site.choisir(self.s05, self.s04)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(len(self.site.liens), n)
        self.assertTrue(self.installe(self.s04)["complet"])
        self.assertEqual(self.g.ranges(self.racine), [])
        # decoche de nouveau, 15 jours plus tard : efface
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True)
        self.assertEqual(len(self.g.ranges(self.racine)), 1)
        self.horloge.decalage = 15 * 86400
        self.assertTrue(any(t[0] == "purger" for t in self.g.travail(self.g.plan, self.com, self.g.etat())))
        self.assertIs(self.appliquer(), True)
        self.assertEqual(self.g.ranges(self.racine), [])

    def test_liberer_la_place_et_paquet_a_la_main_jamais_efface(self):
        self.site.choisir(self.s05, self.s04)
        self.assertIs(self.appliquer(), True)
        # paquet pose a la main avec le meme nom qu'un secteur choisi : mis de cote dans _a_la_main
        main = os.path.join(self.com, "aeroclubmanager-scene-06-alpes-maritimes")
        os.makedirs(main)
        ecrire(os.path.join(main, "manifest.json"), "{}")
        ecrire(os.path.join(main, "layout.json"), "{\"content\": []}")
        s06 = self.site.ajouter(faire_paquet("aeroclubmanager-scene-06-alpes-maritimes", 1, code="06"))
        self.site.choisir(self.s05, s06)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertTrue(self.installe(s06)["repere"])
        a_la_main = os.listdir(os.path.join(self.racine, "ranges", S.NOM_A_LA_MAIN))
        self.assertEqual(len(a_la_main), 1)
        self.assertEqual(len(self.g.ranges(self.racine)), 1)          # 04 range
        self.site.choisir(self.s05, s06, liberer=True)
        self.assertIs(self.appliquer(), True)
        self.assertEqual(self.g.ranges(self.racine), [])
        self.assertEqual(os.listdir(os.path.join(self.racine, "ranges", S.NOM_A_LA_MAIN)), a_la_main)   # jamais efface
        self.assertEqual(self.g.etat()["liberer_fait"], self.site.plan["liberer_rev"])
        # 30 jours plus tard : toujours la
        self.horloge.decalage = 30 * 86400
        self.g.purger(self.racine)
        self.assertEqual(os.listdir(os.path.join(self.racine, "ranges", S.NOM_A_LA_MAIN)), a_la_main)

    def test_paquet_a_la_main_non_choisi_jamais_touche(self):
        main = os.path.join(self.com, "aeroclubmanager-scene-tallard")
        os.makedirs(main)
        ecrire(os.path.join(main, "manifest.json"), "{}")
        ecrire(os.path.join(main, "layout.json"), "{\"content\": []}")
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True)
        self.site.choisir()
        self.assertIs(self.appliquer(), True)
        self.assertTrue(os.path.isdir(main))
        self.assertIsNone(self.installe(self.s05))
        self.assertIsNone(self.installe(self.site.modeles))        # plus aucun secteur : bibliotheque rangee aussi
        self.g.rapport(force=True)
        e = self.site.etats[-1]
        self.assertEqual([(i["paquet"], i["gere"]) for i in e["installes"]], [("aeroclubmanager-scene-tallard", False)])

    def test_effacement_limite_aux_ranges(self):
        os.makedirs(os.path.join(self.racine, "ranges"), exist_ok=True)
        with self.assertRaises(S.ErreurSecteur):
            self.g.effacer_range(self.racine, self.com)
        with self.assertRaises(S.ErreurSecteur):
            self.g.effacer_range(self.racine, os.path.join(self.racine, "ranges", S.NOM_A_LA_MAIN))
        autre = os.path.join(self.dossier, "autre", "ranges", "1700000000_aeroclubmanager-scene-05-x")
        os.makedirs(autre)
        with self.assertRaises(S.ErreurSecteur):
            self.g.effacer_range(os.path.join(self.dossier, "autre"), autre)
        self.assertTrue(os.path.isdir(autre))

    def test_mise_a_jour_ancienne_version_rangee(self):
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True)
        v2 = self.site.ajouter(faire_paquet(self.s05["paquet"], 2, code="05", date=DATE_2))
        self.site.choisir(v2)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(self.installe(v2)["version"], 2)
        self.assertEqual([(r["paquet"], r["version"]) for r in self.g.ranges(self.racine)], [(self.s05["paquet"], 1)])


class TestGardeFous(Base):
    def test_marge_disque(self):
        self.libre = 20 * S.GO + 1000   # moins que la marge + le secteur
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), False)
        self.assertEqual(self.site.liens, [])
        self.assertTrue(self.g.erreurs and "Pas assez de place" in self.g.erreurs[0], self.g.erreurs)
        self.assertIn("marge de 20,0 Go", self.g.erreurs[0])

    def test_ranges_servent_d_abord(self):
        self.site.choisir(self.s05, self.s04)
        self.assertIs(self.appliquer(), True)
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True)
        self.assertEqual(len(self.g.ranges(self.racine)), 1)
        s13 = self.site.ajouter(faire_paquet("aeroclubmanager-scene-13-bouches", 1, code="13"))
        self.site.choisir(self.s05, s13)
        besoin = s13["taille_zip"] + s13["taille_installee"] + 20 * S.GO
        r = self.g.ranges(self.racine)[0]
        etat_disque = {"libre": besoin - r["octets"] + 10}
        orig = self.g.effacer_range

        def effacer(racine, dossier):
            orig(racine, dossier)
            etat_disque["libre"] += r["octets"]
        self.g.effacer_range = effacer
        self.g.disque_fn = lambda p: Usage(1000 * S.GO, 0, etat_disque["libre"])
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(self.g.ranges(self.racine), [])
        self.assertTrue(self.installe(s13)["complet"])

    def test_zip_piege_refuse(self):
        piege = self.site.ajouter(faire_paquet("aeroclubmanager-scene-83-var", 1, code="83", piege=True))
        self.site.choisir(piege)
        self.assertIs(self.appliquer(), False)
        self.assertIsNone(self.installe(piege))
        self.assertFalse(os.path.exists(os.path.join(self.racine, "telechargements", "dehors.txt")))
        self.assertTrue(any("contenu inattendu" in x for x in self.g.erreurs), self.g.erreurs)

    def test_mentions_obligatoires(self):
        p = self.site.ajouter(faire_paquet("aeroclubmanager-scene-84-vaucluse", 1, code="84", sans_mention=True))
        self.site.choisir(p)
        self.assertIs(self.appliquer(), False)
        self.assertIsNone(self.installe(p))

    def test_file_d_attente_du_site(self):
        self.site.attente = True
        self.site.choisir(self.s05)
        self.g._prochain_plan = 0
        self.assertEqual(self.g.cycle(), "echec")
        self.assertIn("file d'attente", self.g.action)
        self.assertGreaterEqual(self.g._prochain_essai - self.horloge(), 290)
        self.assertEqual(self.g.cycle(), "rien")       # pas de nouvel essai avant la fin de l'attente
        self.site.attente = False
        self.horloge.decalage = 400
        self.g._prochain_plan = 0
        self.assertEqual(self.g.cycle(), "applique")
        self.assertTrue(self.installe(self.s05)["complet"])
        self.assertEqual(self.site.etats[-1]["rev_appliquee"], self.site.plan["rev"])

    def test_compte_sans_les_decors(self):
        self.site.autorise = False
        self.g._prochain_plan = 0
        self.assertEqual(self.g.cycle(), "non_autorise")
        self.assertEqual(self.site.etats, [])
        self.assertEqual(os.listdir(self.com), [])

    def test_dossiers_2024(self):
        d = [r"C:\Users\x\AppData\Local\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalCache",
             r"C:\Users\x\AppData\Roaming\Microsoft Flight Simulator 2024",
             r"C:\Users\x\AppData\Local\Packages\Microsoft.FlightSimulator_8wekyb3d8bbwe\LocalCache",
             r"C:\Users\x\AppData\Roaming\Microsoft Flight Simulator",
             r"E:\WpSystem\S-1-5-21-1\AppData\Local\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalCache"]
        self.assertEqual(S.dossiers_2024(d), [d[0], d[1], d[4]])


class TestDesinstallation(Base):
    def test_desinstaller(self):
        main = os.path.join(self.com, "aeroclubmanager-scene-tallard")
        os.makedirs(main)
        ecrire(os.path.join(main, "manifest.json"), "{}")
        self.site.choisir(self.s05, self.s04)
        self.assertIs(self.appliquer(), True)
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True)
        autre = os.path.join(self.com, "autre-paquet")
        os.makedirs(autre)
        bilan = ai.desinstaller(self.app, os.path.join(self.app, "traqueur.exe"), journal=lambda *_: None)
        self.assertEqual(sorted(os.path.basename(x) for x in bilan["secteurs"]["retires"]), sorted([self.s05["paquet"], S.PAQUET_MODELES]))
        self.assertEqual(sorted(os.listdir(self.com)), ["aeroclubmanager-scene-tallard", "autre-paquet"])
        self.assertFalse(os.path.exists(self.racine))


class TestIntegration(unittest.TestCase):
    def test_version(self):
        self.assertGreaterEqual(int(re.search(r"^VERSION_ACTUELLE = (\d+)", SOURCE, re.M).group(1)), 31)

    def test_fil_a_part_exe_seulement(self):
        self.assertIn("import acm_secteurs", SOURCE)
        m = re.search(r"\n# v31 \(05/12/2026\) : d.cors par secteurs.*?\.demarrer\(\)\n", SOURCE, re.S)
        self.assertTrue(m, "bloc v31 absent")
        bloc = m.group(0)
        self.assertIn("getattr(sys, 'frozen', False)", bloc)
        self.assertIn("acm_secteurs.Secteurs(BASE_URL, API_TOKEN, requests, journal, msfs_ouvert", bloc)
        self.assertIn(".demarrer()", bloc)
        self.assertIn("acm_secteurs.dossiers_2024(", bloc)

    def test_build_teste(self):
        with open(os.path.join(RACINE, ".github", "workflows", "build.yml"), encoding="utf-8") as f:
            self.assertIn("tests/test_v31.py", f.read())


if __name__ == "__main__":
    unittest.main(verbosity=2)
