# -*- coding: utf-8 -*-
"""acm_avions.py (v37, 25/12/2026) : les avions AeroClubManager CHOISIS par le pilote sur le site (page « Les avions AeroClubManager »).

Regle du proprietaire : jamais de telechargement sans l'accord du pilote. Le plan du site (avions_plan) ne contient que ce qu'il a
choisi ; sans reponse de sa part il est vide et ce module ne fait rien. Meme socle que les decors par secteurs (acm_secteurs) :
fil a part, rien pendant que le simulateur tourne, reprise apres coupure, empreinte SHA-256, place libre gardee.

Un avion = UN paquet du simulateur, assemble ici a partir de morceaux de moins de 1 Go (communs + un par modele choisi) ; layout.json est
recompose avec les seuls fichiers presents. Changer de modeles ou mettre a jour ne telecharge que les morceaux qui manquent, les autres
sont repris du paquet installe (liens physiques, sans copie).
Dossier de travail : AeroClubManager-avions, a cote de Community. Un paquet sans notre repere acm_avion.json (pose a la main) n'est
jamais touche, sauf l'ancien paquet installe par le traqueur lui-meme (v15 a v36, « anciens ») et seulement si l'avion est choisi."""
import json
import os
import re
import shutil
import zipfile

import acm_secteurs as S
from acm_secteurs import MO, Attente, ErreurSecteur, Interrompu, Replan, lire_json, octets_txt, vrai_dossier

RE_PAQUET = re.compile(r"^aeroclubmanager-acm[a-z0-9]{1,30}$")
RE_MORCEAU = re.compile(r"^aeroclubmanager-avion-[a-z0-9-]{3,80}$")
RE_CODE = re.compile(r"^[a-z0-9]{2,20}$")
CODES = {"aeroclubmanager-acm400": "acm400", "aeroclubmanager-acmpendulaire": "pendulaire"}   # pour dire au site « pose a la main »
NOM_RACINE = "AeroClubManager-avions"
FICHIER_ETAT = "avions_etat.json"
REPERE = "acm_avion.json"
SOUS = ("telechargements", "assemblage", "poubelle")
MARGE_GO = 10


def chemin_sur(rel):
    return bool(rel) and not rel.startswith("/") and "\\" not in rel and ":" not in rel and not any(p in ("", ".", "..") for p in rel.split("/"))


def morceaux_presents(dossier):
    """{base: contenu de acm_piece/<base>.json} des morceaux dont TOUS les fichiers sont la, a la bonne taille."""
    r, d = {}, os.path.join(dossier, "acm_piece")
    for n in (os.listdir(d) if vrai_dossier(d) else []):
        x = lire_json(os.path.join(d, n))
        if not n.endswith(".json") or not isinstance(x, dict) or not isinstance(x.get("contenu"), list):
            continue
        try:
            if all(chemin_sur(e["path"]) and os.path.getsize(os.path.join(dossier, *e["path"].split("/"))) == int(e["size"]) for e in x["contenu"]):
                r[n[:-5]] = x
        except Exception:
            continue
    return r


def lire_repere(dossier, paquet):
    x = lire_json(os.path.join(dossier, REPERE))
    return x if isinstance(x, dict) and x.get("paquet") == paquet and RE_CODE.match(str(x.get("avion") or "")) else None


def octets_paquet(dossier):
    lay = lire_json(os.path.join(dossier, "layout.json"))
    try:
        return sum(int(e.get("size") or 0) for e in lay["content"])
    except Exception:
        return 0


class Avions(S.Secteurs):
    def __init__(self, *a, anciens=None, **k):
        dossier_etat = a[6] if len(a) > 6 else k["dossier_etat"]
        k.setdefault("racine_secours", os.path.join(os.environ.get("LOCALAPPDATA") or dossier_etat, "AeroClubManager", "avions"))
        S.Secteurs.__init__(self, *a, **k)
        self.fichier_etat = os.path.join(dossier_etat, FICHIER_ETAT)
        self.anciens = set(S._norm(x) for x in anciens or [])     # dossiers Community ou un ancien traqueur avait pose l'ACM 400
        self.erreurs = {}
        self._changement = False
        self._cours = None                                        # (code, octets deja recus, octets a recevoir)

    # ------------------------------------------------------------------ site
    def lire_plan(self):
        try:
            r = self.rq.get(self.base_url + "/api_efb.php", params={"action": "avions_plan", "api_token": self.cle}, timeout=20)
            d = r.json()
        except Exception:
            return None
        if r.status_code != 200 or not isinstance(d, dict) or d.get("status") != "success":
            return {"autorise": False} if r.status_code in (400, 403, 404) else None
        return d if d.get("autorise") else {"autorise": False}

    def demander_lien(self, morceau, _version):
        try:
            r = self._post({"action": "avions_lien", "morceau": morceau})
            d = r.json()
        except Exception:
            raise ErreurSecteur("site injoignable, nouvel essai plus tard")
        if not isinstance(d, dict):
            d = {}
        if r.status_code == 503 and d.get("attente"):
            raise Attente(r.headers.get("Retry-After") or d.get("attente"), d.get("message") or "attente")
        if r.status_code == 404 and d.get("replan"):
            raise Replan()
        if r.status_code != 200 or d.get("status") != "success":
            raise ErreurSecteur(d.get("message") or "lien refusé (HTTP %d)" % r.status_code)
        url = str(d.get("url") or "")
        if not (url.startswith("https://") or (url.startswith("http://127.0.0.1:") and self.base_url.startswith("http://127.0.0.1:"))):
            raise ErreurSecteur("adresse de téléchargement refusée")
        if not re.match(r"^[0-9a-f]{64}$", str(d.get("sha256") or "")) or int(d.get("taille") or 0) <= 0:
            raise ErreurSecteur("lien sans empreinte")
        return d

    def rapport(self, com=None, force=False):
        com = self.communaute() if com is None else com
        ok = bool(com and os.path.isdir(com))
        etat = {"version_traqueur": self.version_traqueur, "msfs_ouvert": self._ouvert, "community_ok": ok, "rev": int((self.plan or {}).get("rev") or 0),
                "libre": self.disque(com)[0] if ok else None, "action": self.action[:200], "erreurs": dict(self.erreurs), "progres": self.progres, "avions": {}}
        if ok:
            for p, i in self.inventaire(com).items():
                code = i["code"] or CODES.get(p)
                if code and not i["ancien"]:
                    m = i["repere"] or {}
                    etat["avions"][code] = {"main": not i["repere"], "version": m.get("version") or 0, "qualite": m.get("qualite"),
                                            "modeles": m.get("modeles") or [], "octets": octets_paquet(i["dossier"])}
        empreinte = json.dumps([etat[k] for k in etat if k not in ("progres", "libre")], sort_keys=True)
        t = self.horloge()
        if self._progres_envoye and not self.progres:
            force = True
        if not force and empreinte == self._empreinte_rapport and t - self._dernier_rapport < S.RAPPORT_S:
            return None
        try:
            r = self._post({"action": "avions_etat", "etat": etat}, timeout=20)
            if r.status_code == 200:
                self._empreinte_rapport, self._dernier_rapport, self._progres_envoye = empreinte, t, bool(self.progres)
                if int(r.json().get("rev") or 0) != etat["rev"]:      # pause, annulation, autre choix : plan relu tout de suite
                    self._changement, self._prochain_plan, self._prochain_essai = True, 0.0, 0.0
            return r.status_code
        except Exception:
            return None

    def _rapport_progres(self, _morceau, recu, _total):
        code, deja, total = self._cours
        self.progres = {"avion": code, "recu": int(deja + recu), "total": int(total)}
        t = self.horloge()
        if t - self._dernier_progres >= S.RAPPORT_PROGRES_S:
            self._dernier_progres = t
            self.rapport(force=True)
            if self._changement:
                raise Replan()

    # ------------------------------------------------------------------ inventaire
    def racine_pour(self, com, e=None):
        for r in (os.path.join(os.path.dirname(os.path.normpath(com)), NOM_RACINE), self.racine_secours):
            try:
                for s in SOUS:
                    os.makedirs(os.path.join(r, s), exist_ok=True)
                if vrai_dossier(r) and all(vrai_dossier(os.path.join(r, s)) for s in SOUS):
                    if e is not None:
                        self._memo_com(e, com)["racine"] = r
                    return r
            except Exception:
                continue
        raise ErreurSecteur("aucun dossier de travail utilisable à côté de Community")

    def inventaire(self, com, e=None):
        r = {}
        try:
            noms = os.listdir(com)
        except Exception:
            return r
        for n in noms:
            d = os.path.join(com, n)
            if not RE_PAQUET.match(n) or not os.path.isdir(d):
                continue
            m = lire_repere(d, n) if vrai_dossier(d) else None
            r[n] = {"dossier": d, "repere": m, "code": m["avion"] if m else None,
                    "ancien": not m and n == "aeroclubmanager-acm400" and vrai_dossier(d) and S._norm(com) in self.anciens}
        return r

    @staticmethod
    def plan_propre(plan):
        """Avions du plan aux noms et empreintes valides ; un avion mal decrit est ignore ET protege (jamais retire)."""
        bons, abimes = [], set(str(x) for x in plan.get("inconnus") or [])
        for g in plan.get("garder") or []:
            try:
                ok = (RE_CODE.match(g["avion"]) and RE_PAQUET.match(g["paquet"]) and g["morceaux"] and int(g["version"]) > 0
                      and all(RE_MORCEAU.match(m["id"]) and RE_MORCEAU.match(m["base"]) and re.match(r"^[0-9a-f]{64}$", m["empreinte"])
                              and re.match(r"^[0-9a-f]{64}$", m["sha256"]) and int(m["taille_zip"]) > 0 for m in g["morceaux"]))
            except Exception:
                ok = False
            bons.append(g) if ok else abimes.add(str(g.get("avion") if isinstance(g, dict) else ""))
        return bons, abimes

    def travail(self, plan, com, e=None):
        inv, (garder, abimes), t = self.inventaire(com), self.plan_propre(plan), []
        voulus = set(g["paquet"] for g in garder)
        for p, i in inv.items():
            if i["repere"] and p not in voulus and i["code"] not in abimes:
                t.append(("retirer", p))
        for g in garder:
            i = inv.get(g["paquet"])
            if g.get("gel") or (i and not i["repere"] and not i["ancien"]) or plan.get("pause"):
                continue        # mise a jour pas acceptee, avion pose a la main, ou pause
            if not i or not self.conforme(i, g):
                t.append(("poser", g["paquet"]))
        return t

    @staticmethod
    def conforme(i, g):
        m = i["repere"]
        if not m or not all(os.path.isfile(os.path.join(i["dossier"], f)) for f in ("manifest.json", "layout.json")):
            return False
        return (m.get("version") == int(g["version"]) and m.get("qualite") == g["qualite"] and sorted(m.get("modeles") or []) == sorted(g["modeles"])
                and m.get("empreintes") == sorted(x["empreinte"] for x in g["morceaux"]))

    # ------------------------------------------------------------------ retrait
    def retirer(self, com, racine, paquet):
        """Seul effacement dans Community : un paquet a nous (nom ET repere verifies), que le pilote ne veut plus."""
        self.verifier_simulateur(force=True)
        src = os.path.join(com, paquet)
        if (not RE_PAQUET.match(paquet) or not vrai_dossier(src) or os.path.basename(os.path.normpath(com)).lower() != "community"
                or not (lire_repere(src, paquet) or self.inventaire(com)[paquet]["ancien"])):
            raise ErreurSecteur("retrait refusé pour " + paquet)
        dest = os.path.join(racine, "poubelle", "%d_%s" % (int(self.horloge() * 1000), paquet))
        try:
            os.rename(src, dest)
        except OSError:
            if os.path.splitdrive(src)[0].lower() == os.path.splitdrive(dest)[0].lower():
                raise ErreurSecteur("dossier utilisé par un autre programme, nouvel essai plus tard")
            shutil.copytree(src, dest)
            os.remove(os.path.join(src, "manifest.json"))     # sans lui le simulateur ignore le dossier, meme si la suite est coupee
            shutil.rmtree(src)
        return dest

    def vider_poubelle(self, racine):
        p = os.path.join(racine, "poubelle")
        if vrai_dossier(p):
            for n in os.listdir(p):
                shutil.rmtree(os.path.join(p, n), ignore_errors=True)

    def nettoyer_travail(self, racine, garder):
        """Morceaux telecharges ou assemblages commences qui ne servent plus."""
        ids, paquets = set(m["id"] for g in garder for m in g["morceaux"]), set(g["paquet"] for g in garder)
        tel, ass = os.path.join(racine, "telechargements"), os.path.join(racine, "assemblage")
        for n in os.listdir(tel):
            m = re.match(r"^(aeroclubmanager-avion-[a-z0-9-]+)-v1\.zip(\.part)?$", n)
            if m and m.group(1) not in ids:
                os.remove(os.path.join(tel, n))
        for n in os.listdir(ass):
            if RE_PAQUET.match(n) and n not in paquets and vrai_dossier(os.path.join(ass, n)):
                shutil.rmtree(os.path.join(ass, n))

    # ------------------------------------------------------------------ installation
    def extraire_morceau(self, zipf, paquet, m, stage):
        """Zip controle entierement, puis extrait dans l'assemblage ; le repere du morceau est ecrit en dernier."""
        rep = "%s/acm_piece/%s.json" % (paquet, m["base"])
        with zipfile.ZipFile(zipf) as z:
            infos = {i.filename: i for i in z.infolist()}
            if rep not in infos or infos[rep].file_size > 20 * MO:
                raise ErreurSecteur("morceau sans repère")
            x = json.loads(z.read(rep).decode("utf-8"))
            attendu = {"%s/%s" % (paquet, e["path"]): int(e["size"]) for e in x["contenu"]}
            if x.get("empreinte") != m["empreinte"] or len(infos) != len(attendu) + 1 or not all(chemin_sur(n) for n in infos):
                raise ErreurSecteur("contenu inattendu dans le morceau")
            if any(n != rep and (attendu.get(n) != i.file_size or (i.external_attr >> 16) & 0o170000 == 0o120000) for n, i in infos.items()):
                raise ErreurSecteur("contenu inattendu dans le morceau")
            f_rep = os.path.join(stage, "acm_piece", m["base"] + ".json")
            if os.path.exists(f_rep):
                os.remove(f_rep)
            for n, i in infos.items():
                if n == rep:
                    continue
                self.verifier_simulateur()
                c = os.path.join(stage, *n.split("/")[1:])
                os.makedirs(os.path.dirname(c), exist_ok=True)
                with z.open(i) as s, open(c + ".tmp", "wb") as d:
                    shutil.copyfileobj(s, d, MO)
                os.replace(c + ".tmp", c)
            os.makedirs(os.path.dirname(f_rep), exist_ok=True)
            S.ecrire_json(f_rep, x)

    def finir_assemblage(self, stage, installe, g):
        """Morceaux inchanges repris du paquet installe, fichiers en trop retires, layout.json et repere ecrits, tout controle."""
        pris = morceaux_presents(stage)
        contenu = []
        for m in g["morceaux"]:
            x = pris.get(m["base"])
            if not x or x.get("empreinte") != m["empreinte"]:
                x = lire_json(os.path.join(installe, "acm_piece", m["base"] + ".json"))
                for rel in [e["path"] for e in x["contenu"]] + ["acm_piece/%s.json" % m["base"]]:
                    src, c = os.path.join(installe, *rel.split("/")), os.path.join(stage, *rel.split("/"))
                    os.makedirs(os.path.dirname(c), exist_ok=True)
                    if os.path.lexists(c):
                        os.remove(c)
                    try:
                        os.link(src, c)
                    except OSError:
                        shutil.copy2(src, c)
            contenu += x["contenu"]
        attendus = set(os.path.normcase(e["path"].replace("/", os.sep)) for e in contenu)
        attendus |= set(os.path.normcase(os.path.join("acm_piece", m["base"] + ".json")) for m in g["morceaux"])
        for d, _s, fs in os.walk(stage, topdown=False):
            for f in fs:
                if os.path.normcase(os.path.relpath(os.path.join(d, f), stage)) not in attendus:
                    os.remove(os.path.join(d, f))
            if d != stage and not os.listdir(d):
                os.rmdir(d)
        lay = sorted((e for e in contenu if e["path"] != "manifest.json"), key=lambda e: e["path"])
        if len(set(e["path"].lower() for e in lay)) != len(lay):
            raise ErreurSecteur("deux morceaux contiennent le même fichier")
        man = os.path.join(stage, "manifest.json")
        with open(man, encoding="utf-8") as f:
            t = f.read()
        total = "%020d" % sum(int(e["size"]) for e in lay)
        with open(man + ".tmp", "w", encoding="utf-8", newline="") as f:      # remplace, jamais modifie sur place (lien physique)
            f.write(re.sub(r'("total_package_size"\s*:\s*")\d{20}(")', lambda k: k.group(1) + total + k.group(2), t))
        os.replace(man + ".tmp", man)
        S.ecrire_json(os.path.join(stage, "layout.json"), {"content": lay})
        S.ecrire_json(os.path.join(stage, REPERE), {"avion": g["avion"], "paquet": g["paquet"], "version": int(g["version"]), "qualite": g["qualite"],
                                                    "modeles": sorted(g["modeles"]), "empreintes": sorted(m["empreinte"] for m in g["morceaux"])})
        S.controler_paquet(stage, remettre_dates=True)

    def poser(self, com, racine, g, e):
        nom, paquet = g["nom"], g["paquet"]
        cible, stage = os.path.join(com, paquet), os.path.join(racine, "assemblage", paquet)
        os.makedirs(stage, exist_ok=True)
        la = {b: x.get("empreinte") for b, x in (morceaux_presents(cible) if lire_repere(cible, paquet) else {}).items()}
        la_stage = {b: x.get("empreinte") for b, x in morceaux_presents(stage).items()}
        manque = [m for m in g["morceaux"] if m["empreinte"] not in (la.get(m["base"]), la_stage.get(m["base"]))]
        if manque:
            besoin = sum(int(m["taille_installee"]) for m in manque) + max(int(m["taille_zip"]) for m in manque) + self._marge()
            if os.path.splitdrive(racine)[0].lower() != os.path.splitdrive(com)[0].lower():
                besoin += sum(int(m["taille_installee"]) for m in g["morceaux"])
            libre = self._libre(com, racine)
            if libre is not None and libre < besoin:
                raise ErreurSecteur("Pas assez de place : il faut %s libres sur le disque, il y en a %s." % (octets_txt(besoin), octets_txt(libre)))
            total, deja = sum(int(m["taille_zip"]) for m in manque), 0
            self.dire("🛩️ Avions : téléchargement de %s (%s), comme vous l'avez choisi sur le site..." % (nom, octets_txt(total)))
            self._dernier_progres = 0.0
            for k, m in enumerate(manque):
                self.action = "Téléchargement de %s (%d/%d)" % (nom, k + 1, len(manque))
                self._cours = (g["avion"], deja, total)
                zipf = self.telecharger(racine, {"paquet": m["id"], "version": 1, "sha256": m["sha256"], "taille_zip": m["taille_zip"]})
                self.extraire_morceau(zipf, paquet, m, stage)
                os.remove(zipf)
                deja += int(m["taille_zip"])
        self.progres = None
        self.action = "Installation de %s" % nom
        self.finir_assemblage(stage, cible, g)
        self.verifier_simulateur(force=True)
        ancien = self.retirer(com, racine, paquet) if os.path.lexists(cible) else None
        try:
            try:
                os.rename(stage, cible)
            except OSError:
                if os.path.lexists(cible):
                    raise
                self.copie_sure(stage, cible)
            S.controler_paquet(cible)
        except Exception:
            if ancien and not os.path.lexists(cible):
                os.rename(ancien, cible)          # l'avion qui marchait est remis
            raise
        self.anciens.discard(S._norm(com))
        self.dire("✅ Avions : %s installé (visible au prochain démarrage du simulateur)." % nom)

    # ------------------------------------------------------------------ application du plan (simulateur ferme)
    def appliquer(self, plan):
        with self.verrou:
            self.plan, self._changement = plan, False
            com = self.communaute()
            if not com or not os.path.isdir(com) or self.msfs_ouvert():
                return None
            e, erreurs = self.etat(), {}
            garder, _abimes = self.plan_propre(plan)
            try:
                racine = self.racine_pour(com, e)
                self.sauver_etat(e)
                self.vider_poubelle(racine)
                self.nettoyer_travail(racine, garder)
                for quoi, p in self.travail(plan, com):
                    if quoi != "retirer":
                        continue
                    try:
                        self.retirer(com, racine, p)
                        self.dire("🗑️ Avions : %s retiré, comme vous l'avez demandé." % p)
                    except ErreurSecteur as x:
                        erreurs[CODES.get(p, "avions")] = str(x)
                self.vider_poubelle(racine)
                par = dict((g["paquet"], g) for g in garder)
                for quoi, p in self.travail(plan, com):
                    if quoi != "poser":
                        continue
                    try:
                        self.poser(com, racine, par[p], e)
                    except (ErreurSecteur, OSError, zipfile.BadZipFile) as x:
                        txt = str(x) if isinstance(x, ErreurSecteur) else "installation impossible pour le moment (%s)" % x
                        erreurs[par[p]["avion"]] = txt
                        self.dire("⚠️ Avions : %s : %s" % (par[p]["nom"], txt), une_fois=True)
                    self.vider_poubelle(racine)
            except Interrompu:
                self.action = "Simulateur ouvert : reprise à sa fermeture"
                self.dire("⏸️ Avions : simulateur ouvert, téléchargement suspendu (reprise à sa fermeture, rien n'est perdu).", une_fois=True)
                return None
            finally:
                self.progres = None
            self.erreurs = erreurs
            self.action = "" if not erreurs else "Nouvel essai automatique"
            return not erreurs and not self.travail(plan, com)

    def _marge(self):
        try:
            return int(float((self.plan or {}).get("marge_go") or MARGE_GO) * S.GO)
        except Exception:
            return MARGE_GO * S.GO

    def cycle(self):
        t, ouvert = self.horloge(), self.msfs_ouvert()
        if t >= self._prochain_plan:
            plan = self.lire_plan()
            if plan is None:
                self._prochain_plan = t + S.PLAN_FERME_S
            elif not plan.get("autorise"):
                self.autorise, self.plan, self._prochain_plan = False, None, t + S.NON_AUTORISE_S
                return "non_autorise"
            else:
                self.autorise, self.plan = True, plan
                self._prochain_plan = t + (S.PLAN_OUVERT_S if ouvert else S.PLAN_FERME_S)
        if not self.autorise or not self.plan:
            return "rien"
        com, resultat = self.communaute(), "rien"
        a_faire = self.travail(self.plan, com) if com and os.path.isdir(com) else []
        if a_faire and ouvert:
            self.action = "Simulateur ouvert : votre choix sera appliqué à sa fermeture"
        elif a_faire and t >= self._prochain_essai:
            try:
                ok = self.appliquer(self.plan)
            except Attente as a:
                ok, self._prochain_essai = False, self.horloge() + a.secondes
                self.action = "Votre tour arrive : nouvel essai dans %d min" % max(1, a.secondes // 60)
            except Replan:
                ok, self._prochain_plan, self._prochain_essai = None, 0.0, 0.0
            resultat = {True: "applique", False: "echec", None: "suspendu"}[ok]
            if ok:
                self._echecs = 0
            elif ok is False:
                self._echecs += 1
                if self._prochain_essai <= self.horloge():
                    self._prochain_essai = self.horloge() + min(3600, 120 * 2 ** min(self._echecs - 1, 5))
        elif not a_faire:
            self.erreurs, self.action = {}, ""
        self._changement = False
        self.rapport(com)
        return resultat

    def boucle(self):
        while not self.arret.is_set():
            try:
                self.cycle()
            except Exception as x:
                self.dire("⚠️ Avions : %s (nouvel essai dans quelques minutes)." % x, une_fois=True)
            self.arret.wait(S.PAS_FIL_S)


def desinstaller(dossier_app, journal=print):
    """Desinstalleur : retire les avions installes par ce module (nom et repere verifies) et le dossier AeroClubManager-avions."""
    bilan = {"retires": [], "echecs": []}
    e = lire_json(os.path.join(dossier_app, FICHIER_ETAT), {})
    for com, x in ((e.get("communautes") or {}) if isinstance(e, dict) else {}).items():
        if not isinstance(x, dict) or os.path.basename(os.path.normpath(com)).lower() != "community" or not vrai_dossier(com):
            continue
        cibles = [os.path.join(com, n) for n in os.listdir(com) if RE_PAQUET.match(n) and vrai_dossier(os.path.join(com, n)) and lire_repere(os.path.join(com, n), n)]
        r = x.get("racine")
        if isinstance(r, str) and vrai_dossier(r) and os.path.basename(os.path.normpath(r)).lower() in (NOM_RACINE.lower(), "avions"):
            cibles += [os.path.join(r, s) for s in SOUS if vrai_dossier(os.path.join(r, s))]
        for d in cibles:
            try:
                shutil.rmtree(d)
                bilan["retires"].append(d)
                journal("Avion retiré : %s" % d)
            except Exception as err:
                bilan["echecs"].append(d)
                journal("Impossible de retirer %s (%s)." % (d, err))
        try:
            os.rmdir(r)
        except Exception:
            pass
    return bilan
