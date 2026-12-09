# -*- coding: utf-8 -*-
"""Tests de la v32 du traqueur (GitHub Actions : python tests/test_v32.py, windows-latest ; en local, dossier de travail choisi par
ACM_TEST_DOSSIER, jamais TEMP si cette variable est donnee). Reprend le faux site et le faux Community de test_v31.py.
Decors de SAISON (acm_secteurs.py v32) :
 1. premiere installation en decembre : paquet de saison « hiver » d'abord, puis la bibliotheque SANS saisonniers (v7), puis les
    secteurs ; un seul paquet de saison dans Community ; variante renvoyee au site ;
 2. changement de saison (avril) : « floraison » pose, PUIS « hiver » range (recuperable) ; retour en hiver dans les 14 jours :
    remis sans telechargement ;
 3. plan sans saison (site revenu en arriere) : bibliotheque complete (v6) reposee, paquet de saison range : jamais de doublon ;
 4. plan de la v31 (sans les cles de saison) : comportement v31 inchange ;
 5. saison en echec (empreinte fausse) : bibliotheque et secteurs attendent, rien de casse ;
 6. plan de saison faux (calendrier vers un paquet au mauvais nom, empreinte absente) : ignore, bibliotheque complete ;
 7. plus aucun secteur choisi : saison et bibliotheque rangees ;
 8. repere acm_secteur.json absent du paquet de saison : refuse ;
 9. desinstalleur : paquet de saison retire ; 10. integration (version 32, CI).
"""
import os
import re
import sys
import time
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
import test_v31 as T  # noqa: E402
from test_v31 import S, ai, faire_paquet  # noqa: E402

VARIANTES = ("hiver", "floraison", "printemps", "ete", "automne")
CAL = {"1": "hiver", "2": "hiver", "3": "hiver", "4": "floraison", "5": "printemps", "6": "ete", "7": "ete", "8": "ete", "9": "ete",
       "10": "automne", "11": "automne", "12": "hiver"}


def entree(p):
    return {"paquet": p["paquet"], "version": p["version"], "sha256": p["sha256"], "taille_zip": p["taille_zip"],
            "taille_installee": p["taille_installee"], "fichiers": p["fichiers"]}


def paquet_saison(v, version=1, sans_repere=False):
    p = faire_paquet(S.PREFIXE_SAISON + v, version, code="saison-" + v, sans_mention=True)
    if sans_repere:
        import io, zipfile, hashlib
        src = zipfile.ZipFile(io.BytesIO(p["zip"])); tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w") as z:
            for i in src.infolist():
                if not i.filename.endswith("/acm_secteur.json"):
                    z.writestr(i, src.read(i))
        p["zip"] = tampon.getvalue(); p["sha256"] = hashlib.sha256(p["zip"]).hexdigest(); p["taille_zip"] = len(p["zip"])
    return p


class FauxSiteSaisons(T.FauxSite):
    def __init__(self):
        T.FauxSite.__init__(self)
        self.saison = None              # {"calendrier": ..., "variantes": {v: paquet}}
        self.modeles_saisons = None

    def vue_plan(self):
        d = T.FauxSite.vue_plan(self)
        if d.get("autorise") and self.saison and self.modeles_saisons:
            d["modeles_saisons"] = entree(self.modeles_saisons)
            d["saison"] = {"calendrier": self.saison["calendrier"], "variantes": {v: entree(p) for v, p in self.saison["variantes"].items()}}
        return d


def date(mois, jour=15):
    return time.mktime((2026 if mois > 6 else 2027, mois, jour, 12, 0, 0, 0, 0, -1))


class Base(T.Base):
    def setUp(self):
        T.Base.setUp(self)
        self.site.fermer()
        self.site = FauxSiteSaisons()
        self.m6 = self.site.ajouter(faire_paquet(S.PAQUET_MODELES, 6, modeles=True))
        self.m7 = self.site.ajouter(faire_paquet(S.PAQUET_MODELES, 7, modeles=True))
        self.site.modeles = self.m6
        self.sai = {v: self.site.ajouter(paquet_saison(v)) for v in VARIANTES}
        self.site.saison = {"calendrier": dict(CAL), "variantes": dict(self.sai)}
        self.site.modeles_saisons = self.m7
        self.s05 = self.site.ajouter(faire_paquet("aeroclubmanager-scene-05-hautes-alpes", 1, code="05"))
        self.g = S.Secteurs(self.site.adresse, T.CLE, T.requests, self.journal.append, lambda: self.ouvert, lambda: self.com, self.app,
                            version_traqueur=32, horloge=self.horloge, disque=lambda p: T.Usage(1000 * S.GO, 0, self.libre),
                            racine_secours=os.path.join(self.dossier, "secours"))
        self.au(12)

    def au(self, mois, jour=15):
        self.horloge.decalage = date(mois, jour) - time.time()

    def saisons_installees(self):
        return sorted(n for n in os.listdir(self.com) if S.est_saison(n))

    def biblio(self):
        i = S.lire_paquet(os.path.join(self.com, S.PAQUET_MODELES)) if os.path.isdir(os.path.join(self.com, S.PAQUET_MODELES)) else None
        return i and i["complet"] and i["version"]


class TestSaisons(Base):
    def test_premiere_installation_en_hiver(self):
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual([c[0] for c in self.site.liens], [S.PREFIXE_SAISON + "hiver", S.PAQUET_MODELES, self.s05["paquet"]])
        self.assertEqual(self.site.liens[1], (S.PAQUET_MODELES, 7))
        self.assertEqual(self.saisons_installees(), [S.PREFIXE_SAISON + "hiver"])
        self.assertEqual(self.biblio(), 7)
        self.assertEqual(self.g.travail(self.g.plan, self.com, self.g.etat()), [])
        self.g.rapport(force=True)
        e = self.site.etats[-1]
        self.assertEqual(e["saison"], "hiver")
        self.assertEqual(e["version_traqueur"], 32)
        self.assertIn((S.PREFIXE_SAISON + "hiver", "saison-hiver", 1, True), [(i["paquet"], i["code"], i["version"], i["gere"]) for i in e["installes"]])

    def test_changement_de_saison_puis_retour(self):
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.au(4, 2)
        t = self.g.travail(self.g.plan, self.com, self.g.etat())
        self.assertEqual(t, [("poser", S.PREFIXE_SAISON + "floraison"), ("ranger_saison", S.PREFIXE_SAISON + "hiver")])
        n = len(self.site.liens)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(self.site.liens[n:], [(S.PREFIXE_SAISON + "floraison", 1)])     # ni la bibliotheque ni les secteurs
        self.assertEqual(self.saisons_installees(), [S.PREFIXE_SAISON + "floraison"])
        self.assertEqual([r["paquet"] for r in self.g.ranges(self.racine)], [S.PREFIXE_SAISON + "hiver"])
        # retour en hiver (horloge du PC changee) : remis depuis les ranges, sans telechargement
        self.au(3, 20)
        n = len(self.site.liens)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(self.site.liens[n:], [])
        self.assertEqual(self.saisons_installees(), [S.PREFIXE_SAISON + "hiver"])

    def test_plan_sans_saison_bibliotheque_complete(self):
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.site.saison = None
        self.site.plan["rev"] += 1
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(self.biblio(), 6)
        self.assertEqual(self.saisons_installees(), [])
        self.assertTrue(any(r["paquet"] == S.PREFIXE_SAISON + "hiver" for r in self.g.ranges(self.racine)))

    def test_plan_v31_inchange(self):
        self.site.saison = None
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual([c[0] for c in self.site.liens], [S.PAQUET_MODELES, self.s05["paquet"]])
        self.assertEqual(self.biblio(), 6)
        self.assertEqual(self.saisons_installees(), [])

    def test_saison_en_echec(self):
        self.site.corrompre.add((S.PREFIXE_SAISON + "hiver", 1))
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), False)
        self.assertEqual(self.saisons_installees(), [])
        self.assertFalse(self.biblio())
        self.assertFalse(os.path.isdir(os.path.join(self.com, self.s05["paquet"])))
        self.assertTrue(any("décors de saison" in x for x in self.g.erreurs), self.g.erreurs)

    def test_saison_en_echec_garde_l_ancienne_bibliotheque(self):
        self.site.saison = None
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)          # v6 complete installee
        self.site.saison = {"calendrier": dict(CAL), "variantes": dict(self.sai)}
        self.site.corrompre.add((S.PREFIXE_SAISON + "hiver", 1))
        self.assertIs(self.appliquer(), False)
        self.assertEqual(self.biblio(), 6)                              # jamais la v7 sans sa saison
        self.assertEqual(self.saisons_installees(), [])

    def test_plan_de_saison_faux_ignore(self):
        mauvais = dict(self.sai)
        mauvais["hiver"] = dict(self.sai["hiver"], paquet="aeroclubmanager-scene-05-hautes-alpes")
        self.site.saison = {"calendrier": dict(CAL), "variantes": mauvais}
        m, gs = S.modeles_et_saison(self.site.vue_plan(), 12)
        self.assertIsNone(gs)
        self.assertEqual(m["version"], 6)
        p = self.site.vue_plan(); p["saison"]["variantes"]["ete"]["sha256"] = "abc"
        self.assertIsNone(S.modeles_et_saison(p, 7)[1])
        p = self.site.vue_plan(); p["saison"]["calendrier"]["7"] = "canicule"
        self.assertIsNone(S.modeles_et_saison(p, 7)[1])
        p = self.site.vue_plan(); p["modeles_saisons"]["paquet"] = "autre"
        self.assertIsNone(S.modeles_et_saison(p, 12)[1])
        self.site.saison = {"calendrier": dict(CAL), "variantes": dict(self.sai)}
        self.assertEqual(S.modeles_et_saison(self.site.vue_plan(), 8)[1]["paquet"], S.PREFIXE_SAISON + "ete")
        self.site.choisir(self.s05)
        self.site.saison = {"calendrier": dict(CAL), "variantes": mauvais}
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(self.biblio(), 6)
        self.assertEqual(self.saisons_installees(), [])

    def test_aucun_secteur_tout_range(self):
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.site.choisir()
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.assertEqual(self.saisons_installees(), [])
        self.assertFalse(self.biblio())

    def test_repere_obligatoire(self):
        self.sai["hiver"] = self.site.ajouter(paquet_saison("hiver", sans_repere=True))
        self.site.saison = {"calendrier": dict(CAL), "variantes": dict(self.sai)}
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), False)
        self.assertEqual(self.saisons_installees(), [])
        self.assertTrue(any("repère" in x for x in self.g.erreurs), self.g.erreurs)

    def test_simulateur_ouvert_au_changement(self):
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        self.au(10, 1)
        self.ouvert = True
        self.assertIsNone(self.appliquer())
        self.assertEqual(self.saisons_installees(), [S.PREFIXE_SAISON + "hiver"])


class TestDesinstallation(Base):
    def test_desinstaller_retire_la_saison(self):
        self.site.choisir(self.s05)
        self.assertIs(self.appliquer(), True, self.g.erreurs)
        bilan = ai.desinstaller(self.app, os.path.join(self.app, "traqueur.exe"), journal=lambda *_: None)
        self.assertIn(S.PREFIXE_SAISON + "hiver", [os.path.basename(x) for x in bilan["secteurs"]["retires"]])
        self.assertEqual(self.saisons_installees(), [])


class TestIntegration(unittest.TestCase):
    def test_version(self):
        self.assertGreaterEqual(int(re.search(r"^VERSION_ACTUELLE = (\d+)", T.SOURCE, re.M).group(1)), 32)   # v33 : 32 ou plus

    def test_build_teste(self):
        for f in ("build.yml", "installateur.yml"):
            with open(os.path.join(T.RACINE, ".github", "workflows", f), encoding="utf-8") as h:
                self.assertIn("tests/test_v32.py", h.read())


if __name__ == "__main__":
    unittest.main(verbosity=2)
