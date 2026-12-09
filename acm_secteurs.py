# -*- coding: utf-8 -*-
"""acm_secteurs.py (v31, 05/12/2026) : decors par secteurs (scene fixe) choisis dans la tablette, installes par le traqueur.

Le pilote coche des secteurs dans la tablette (Vie au sol > Decors) ; le site garde son choix. Ce module, dans un fil a part :
  1. lit le plan du site (secteurs_plan : secteurs a garder, version, empreinte SHA-256, tailles ; bibliotheque de modeles) ;
  2. SIMULATEUR FERME SEULEMENT : telecharge les zips (lien temporaire secteurs_lien, reprise apres coupure par Range, fichier
     .part), verifie taille et empreinte, extrait seulement le dossier du paquet, remet les dates des fichiers (layout.json),
     controle chaque fichier, puis installe dans Community par renommage (ou copie sure, manifest.json en dernier) ;
  3. range les secteurs decoches (et les anciennes versions) dans AeroClubManager-secteurs\\ranges, a cote de Community :
     recuperables sans telechargement ; effaces apres 14 jours, ou tout de suite si le pilote demande « Liberer la place »,
     ou quand la place manque pour un secteur choisi (les plus anciens d'abord). Rien d'autre n'est jamais efface ;
  4. un paquet pose a la main (sans acm_secteur.json) n'est jamais touche s'il n'est pas choisi ; s'il est choisi, il est mis
     de cote dans ranges\\_a_la_main (jamais efface) et remplace par la version du site ;
  5. garde une marge libre sur le disque (20 Go par defaut, donnee par le site) ; s'arrete des que le simulateur s'ouvre
     (le .part reste, la reprise se fait a sa fermeture) ;
  6. renvoie au site l'etat du PC (secteurs_etat : place libre, paquets installes et ranges, progression, erreurs), aussi
     pendant que le simulateur tourne (lecture seule), toutes les 10 minutes et a chaque changement.

v32 (07/12/2026) : DECORS DE SAISON. Si le plan du site annonce « saison » (calendrier mois -> variante, et un paquet par variante :
aeroclubmanager-scene-saison-<variante>) et « modeles_saisons » (bibliotheque SANS les modeles saisonniers), le traqueur installe
cette bibliotheque et LE paquet de la saison du mois en cours (mois du PC), simulateur ferme ; au changement de saison il pose le
nouveau puis range l'ancien. Un modele saisonnier n'est defini qu'a un seul endroit : jamais deux paquets de saison installes, jamais
un paquet de saison avec la bibliotheque complete (plan sans saison : la bibliotheque complete « modeles » est reposee, puis le paquet
de saison range). Ordre : saison d'abord, bibliotheque ensuite (un instant de doublon vaut mieux que des arbres absents) ; si la
saison echoue, la bibliotheque et les secteurs attendent.
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import zipfile

PREFIXE = "aeroclubmanager-scene-"
PAQUET_MODELES = "aeroclubmanager-scene-modeles"
RE_PAQUET = re.compile(r"^aeroclubmanager-scene-[A-Za-z0-9][A-Za-z0-9-]{0,90}$")
RE_RANGE = re.compile(r"^(\d{9,11})_(aeroclubmanager-scene-[A-Za-z0-9][A-Za-z0-9-]{0,90})$")
RE_CODE = re.compile(r"^[A-Za-z0-9]{1,8}(-[A-Za-z0-9]{1,12}){0,2}$")
PREFIXE_SAISON = "aeroclubmanager-scene-saison-"            # v32 : un paquet par saison, un seul installe a la fois
RE_SAISON = re.compile(r"^aeroclubmanager-scene-saison-([a-z]{3,12})$")
NOM_RACINE = "AeroClubManager-secteurs"     # a cote de Community (meme disque : installation par simple renommage)
NOM_A_LA_MAIN = "_a_la_main"                # paquets poses a la main, mis de cote : jamais effaces par le traqueur
FICHIER_ETAT = "secteurs_etat.json"         # dans le dossier du traqueur (lu aussi par le desinstalleur)
EPOQUE = 116444736000000000                 # FILETIME du 01/01/1970
GO = 1 << 30
MO = 1 << 20
MARGE_GO_DEFAUT = 20
RANGEMENT_JOURS_DEFAUT = 14
PAS_FIL_S = 60                  # le fil se reveille toutes les minutes
PLAN_FERME_S = 300              # plan relu toutes les 5 min simulateur ferme
PLAN_OUVERT_S = 600             # toutes les 10 min simulateur ouvert (rien n'est fait, seulement l'etat affiche)
RAPPORT_S = 600                 # etat renvoye au moins toutes les 10 min
RAPPORT_PROGRES_S = 30          # pendant un telechargement
NON_AUTORISE_S = 3600           # compte sans les decors (ou site sans la fonction) : on redemande toutes les heures
VERIF_SIMU_S = 5                # simulateur verifie toutes les 5 s pendant un telechargement


def est_saison(paquet):
    return bool(RE_SAISON.match(str(paquet or "")))


def _entree_ok(g):
    try:
        return (RE_PAQUET.match(str(g.get("paquet") or "")) is not None and int(g.get("version") or 0) > 0
                and re.match(r"^[0-9a-f]{64}$", str(g.get("sha256") or "")) is not None and int(g.get("taille_zip") or 0) > 0)
    except Exception:
        return False


def modeles_et_saison(plan, mois):
    """v32 : (bibliotheque a installer, paquet de saison ou None). Saison seulement si le plan l'annonce en entier et sans faute
    (calendrier, variante du mois, paquet au bon nom, bibliotheque sans les modeles saisonniers) ; sinon la bibliotheque complete."""
    m = plan.get("modeles") if isinstance(plan.get("modeles"), dict) else None
    s, ms = plan.get("saison"), plan.get("modeles_saisons")
    if not isinstance(s, dict) or not isinstance(ms, dict) or ms.get("paquet") != PAQUET_MODELES or not _entree_ok(ms):
        return m, None
    cal = s.get("calendrier") if isinstance(s.get("calendrier"), dict) else {}
    v = str(cal.get(str(int(mois))) or "")
    g = (s.get("variantes") or {}).get(v) if isinstance(s.get("variantes"), dict) else None
    if not v or not isinstance(g, dict) or g.get("paquet") != PREFIXE_SAISON + v or not est_saison(g["paquet"]) or not _entree_ok(g):
        return m, None
    return ms, dict(g, nom="décors de saison (%s)" % v, variante=v)


class Interrompu(Exception):
    """Simulateur ouvert (ou traqueur arrete) : on s'arrete proprement, le .part reste pour la reprise."""


class Attente(Exception):
    """Le site demande d'attendre (beaucoup de telechargements en cours)."""
    def __init__(self, secondes, message):
        Exception.__init__(self, message)
        self.secondes = max(30, min(3600, int(secondes or 300)))


class Replan(Exception):
    """Catalogue change pendant l'application : relire le plan."""


class ErreurSecteur(Exception):
    pass


def octets_txt(n):
    n = float(n or 0)
    if n >= GO:
        return ("%.1f Go" % (n / GO)).replace(".", ",")
    return "%d Mo" % max(1, round(n / MO))


def _norm(p):
    return os.path.normcase(os.path.normpath(p or ""))


def est_lien(chemin):
    try:
        if os.path.islink(chemin):
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(chemin):
            return True
    except Exception:
        return True
    return False


def vrai_dossier(chemin):
    return os.path.isdir(chemin) and not est_lien(chemin)


def dossiers_2024(dossiers):
    """Dossiers de configuration du simulateur 2024 seulement (les decors sont faits pour lui) : Microsoft Store (Limitless,
    aussi sur X:\\WpSystem) ou Steam (« Microsoft Flight Simulator 2024 »)."""
    r = []
    for d in dossiers or []:
        b = _norm(d)
        if "microsoft.limitless_" in b or os.path.basename(b) == "microsoft flight simulator 2024":
            r.append(d)
    return r


def lire_json(f, defaut=None):
    try:
        with open(f, encoding="utf-8") as h:
            x = json.load(h)
        return x
    except Exception:
        return defaut


def ecrire_json(f, x):
    tmp = f + ".tmp"
    with open(tmp, "w", encoding="utf-8") as h:
        json.dump(x, h, indent=1, ensure_ascii=False)
    os.replace(tmp, f)


def sha256_fichier(f):
    h = hashlib.sha256()
    with open(f, "rb") as x:
        for bloc in iter(lambda: x.read(MO), b""):
            h.update(bloc)
    return h.hexdigest()


def lire_paquet(dossier, nom=None):
    """Ce qu'on sait d'un dossier de paquet : nom, code et version (acm_secteur.json, ou acm_version_modeles.txt pour la
    bibliotheque), repere du systeme des secteurs, complet (manifest.json + layout.json), taille d'apres layout.json."""
    nom = nom or os.path.basename(os.path.normpath(dossier))
    info = {"paquet": nom, "code": None, "version": None, "repere": False, "complet": False, "octets": 0}
    a = lire_json(os.path.join(dossier, "acm_secteur.json"))
    if isinstance(a, dict) and a.get("paquet") == nom:
        info["repere"] = True
        try:
            info["version"] = int(a.get("version"))
        except Exception:
            info["version"] = None
        c = str(a.get("code") or "")
        info["code"] = c if RE_CODE.match(c) else None
    elif nom == PAQUET_MODELES:
        try:
            with open(os.path.join(dossier, "acm_version_modeles.txt"), encoding="utf-8") as h:
                info["version"] = int(h.read().strip())
        except Exception:
            pass
    lay = lire_json(os.path.join(dossier, "layout.json"))
    info["complet"] = isinstance(lay, dict) and os.path.isfile(os.path.join(dossier, "manifest.json"))
    if isinstance(lay, dict):
        try:
            info["octets"] = sum(int(e.get("size") or 0) for e in lay.get("content") or []) + \
                sum(os.path.getsize(os.path.join(dossier, f)) for f in ("layout.json", "manifest.json") if os.path.isfile(os.path.join(dossier, f)))
        except Exception:
            pass
    return info


def controler_paquet(dossier, remettre_dates=False):
    """Chaque fichier de layout.json present, a la bonne taille (et, a l'installation, a la date de layout.json : l'index des
    BGL du paquet contient ces dates). Leve ErreurSecteur sinon."""
    lay = lire_json(os.path.join(dossier, "layout.json"))
    if not isinstance(lay, dict) or not os.path.isfile(os.path.join(dossier, "manifest.json")):
        raise ErreurSecteur("paquet incomplet (manifest.json ou layout.json absent)")
    contenu = lay.get("content") or []
    if not contenu:
        raise ErreurSecteur("paquet vide")
    for e in contenu:
        rel = str(e.get("path") or "")
        if not rel or rel.startswith("/") or ".." in rel.split("/") or ":" in rel or "\\" in rel:
            raise ErreurSecteur("chemin anormal dans layout.json")
        f = os.path.join(dossier, *rel.split("/"))
        if not os.path.isfile(f) or os.path.getsize(f) != int(e.get("size") or 0):
            raise ErreurSecteur("fichier manquant ou abime : " + rel)
        if remettre_dates:
            d = int(e.get("date") or 0)
            if d > EPOQUE:
                t = (d - EPOQUE) / 1e7
                os.utime(f, (t, t))
    return len(contenu)


class Secteurs:
    def __init__(self, base_url, cle, requests_mod, journal, msfs_ouvert, communaute, dossier_etat, version_traqueur=31,
                 horloge=time.time, disque=shutil.disk_usage, racine_secours=None, attendre=None):
        self.base_url = base_url.rstrip("/")
        self.cle = cle
        self.rq = requests_mod
        self.journal = journal
        self.msfs_ouvert_fn = msfs_ouvert
        self.communaute_fn = communaute
        self.fichier_etat = os.path.join(dossier_etat, FICHIER_ETAT)
        self.version_traqueur = int(version_traqueur)
        self.horloge = horloge
        self.disque_fn = disque
        self.racine_secours = racine_secours or os.path.join(os.environ.get("LOCALAPPDATA") or dossier_etat, "AeroClubManager", "secteurs")
        self.arret = threading.Event()
        self.verrou = threading.Lock()
        self.plan = None
        self.autorise = None
        self.action = ""
        self.erreurs = []
        self.progres = None
        self._dits = set()
        self._prochain_plan = 0.0
        self._prochain_essai = 0.0
        self._echecs = 0
        self._dernier_rapport = 0.0
        self._empreinte_rapport = None
        self._dernier_progres = 0.0
        self._derniere_verif = 0.0
        self._ouvert = False
        self._com_cache = (0.0, None)
        self._progres_envoye = False
        self.fil = None

    # ------------------------------------------------------------------ outils
    def dire(self, texte, une_fois=False):
        if une_fois:
            if texte in self._dits:
                return
            self._dits.add(texte)
        try:
            self.journal(texte)
        except Exception:
            pass

    def msfs_ouvert(self):
        try:
            self._ouvert = bool(self.msfs_ouvert_fn())
        except Exception:
            self._ouvert = True   # dans le doute : rien n'est touche
        return self._ouvert

    def verifier_simulateur(self, force=False):
        """Pendant un long travail : simulateur verifie toutes les 5 s ; ouvert -> Interrompu."""
        if self.arret.is_set():
            raise Interrompu("traqueur arrete")
        t = self.horloge()
        if force or t - self._derniere_verif >= VERIF_SIMU_S:
            self._derniere_verif = t
            if self.msfs_ouvert():
                raise Interrompu("simulateur ouvert")

    def communaute(self):
        t, c = self._com_cache
        if c and time.time() - t < 1800 and os.path.isdir(c):
            return c
        try:
            c = self.communaute_fn()
        except Exception:
            c = None
        self._com_cache = (time.time(), c)
        return c

    def etat(self):
        e = lire_json(self.fichier_etat, {})
        if not isinstance(e, dict):
            e = {}
        e.setdefault("rev_appliquee", 0)
        e.setdefault("liberer_fait", 0)
        if not isinstance(e.get("communautes"), dict):
            e["communautes"] = {}
        return e

    def sauver_etat(self, e):
        try:
            ecrire_json(self.fichier_etat, e)
        except Exception as x:
            self.dire("⚠️ Décors : état local non enregistré (%s)." % x, une_fois=True)

    def _memo_com(self, e, com):
        return e["communautes"].setdefault(com, {"racine": None, "installes": {}})

    def racine_pour(self, com, e=None):
        """AeroClubManager-secteurs a cote de Community (meme disque) ; sinon %LOCALAPPDATA%\\AeroClubManager\\secteurs."""
        for r in (os.path.join(os.path.dirname(os.path.normpath(com)), NOM_RACINE), self.racine_secours):
            try:
                os.makedirs(os.path.join(r, "telechargements"), exist_ok=True)
                os.makedirs(os.path.join(r, "ranges", NOM_A_LA_MAIN), exist_ok=True)
                if vrai_dossier(r):
                    if e is not None:
                        self._memo_com(e, com)["racine"] = r
                    return r
            except Exception:
                continue
        raise ErreurSecteur("aucun dossier de travail utilisable à côté de Community")

    # ------------------------------------------------------------------ inventaire
    def inventaire(self, com, e=None):
        e = self.etat() if e is None else e
        installes = self._memo_com(e, com)["installes"] if com in e["communautes"] else {}
        r = {}
        try:
            noms = os.listdir(com)
        except Exception:
            return r
        for n in noms:
            if not RE_PAQUET.match(n):
                continue
            d = os.path.join(com, n)
            if not vrai_dossier(d):
                continue
            i = lire_paquet(d)
            # gere : venu du systeme des secteurs (repere acm_secteur.json) ou installe par ce traqueur (bibliotheque)
            i["gere"] = bool(i["repere"] or n in installes)
            r[n] = i
        return r

    def ranges(self, racine):
        r = []
        base = os.path.join(racine, "ranges")
        try:
            noms = os.listdir(base)
        except Exception:
            return r
        for n in noms:
            m = RE_RANGE.match(n)
            d = os.path.join(base, n)
            if not m or not vrai_dossier(d):
                continue
            i = lire_paquet(d, nom=m.group(2))
            i["t"] = int(m.group(1))
            i["dossier"] = d
            r.append(i)
        r.sort(key=lambda x: x["t"])
        return r

    def _libre(self, com, racine):
        v = [x for x in (self.disque(com)[0], self.disque(racine)[0]) if x is not None]
        return min(v) if v else None

    def disque(self, chemin):
        try:
            u = self.disque_fn(chemin)
            return int(u.free), int(u.total)
        except Exception:
            return None, None

    # ------------------------------------------------------------------ site
    def _post(self, corps, timeout=30):
        corps = dict(corps)
        corps["api_token"] = self.cle
        return self.rq.post(self.base_url + "/api_efb.php", json=corps, timeout=timeout)

    def lire_plan(self):
        """Plan du site ; None si injoignable. {'autorise': False} : compte sans les decors ou site sans la fonction."""
        try:
            r = self.rq.get(self.base_url + "/api_efb.php", params={"action": "secteurs_plan", "api_token": self.cle}, timeout=20)
        except Exception:
            return None
        try:
            d = r.json()
        except Exception:
            return None
        if r.status_code != 200 or not isinstance(d, dict) or d.get("status") != "success":
            return {"autorise": False} if r.status_code in (400, 403, 404) else None
        if not d.get("autorise"):
            return {"autorise": False}
        return d

    def demander_lien(self, paquet, version):
        try:
            r = self._post({"action": "secteurs_lien", "paquet": paquet, "version": int(version)})
            d = r.json()
        except Exception:
            raise ErreurSecteur("site injoignable pour le lien de téléchargement")
        if r.status_code == 503 and isinstance(d, dict) and d.get("attente"):
            raise Attente(r.headers.get("Retry-After") or d.get("attente"), d.get("message") or "attente")
        if r.status_code == 404 and isinstance(d, dict) and d.get("replan"):
            raise Replan()
        if r.status_code != 200 or not isinstance(d, dict) or d.get("status") != "success":
            raise ErreurSecteur((d.get("message") if isinstance(d, dict) else None) or ("lien refusé (HTTP %d)" % r.status_code))
        url = str(d.get("url") or "")
        if not (url.startswith("https://") or (url.startswith("http://127.0.0.1:") and self.base_url.startswith("http://127.0.0.1:"))):
            raise ErreurSecteur("adresse de téléchargement refusée")
        if not re.match(r"^[0-9a-f]{64}$", str(d.get("sha256") or "")) or int(d.get("taille") or 0) <= 0:
            raise ErreurSecteur("lien sans empreinte")
        return d

    def rapport(self, com=None, force=False):
        """Etat du PC envoye au site (aussi simulateur ouvert : lecture seule des dossiers)."""
        e = self.etat()
        com = self.communaute() if com is None else com
        ok = bool(com and os.path.isdir(com))
        etat = {"version_traqueur": self.version_traqueur, "msfs_ouvert": self._ouvert, "community_ok": ok,
                "disque": {"libre": None, "total": None, "marge": int(self._marge())}, "installes": [], "ranges": [],
                "progres": self.progres, "action": self.action[:200], "erreurs": [str(x)[:240] for x in self.erreurs[:6]],
                "rev_appliquee": int(e.get("rev_appliquee") or 0), "liberer_fait": int(e.get("liberer_fait") or 0),
                "saison": (self.modeles_et_saison(self.plan)[1] or {}).get("variante") if self.plan else None}
        if ok:
            etat["disque"]["libre"], etat["disque"]["total"] = self.disque(com)
            for p, i in sorted(self.inventaire(com, e).items()):
                etat["installes"].append({"paquet": p, "code": i["code"], "version": i["version"], "octets": i["octets"], "gere": i["gere"]})
            racine = (e["communautes"].get(com) or {}).get("racine")
            if racine and os.path.isdir(racine):
                for i in self.ranges(racine):
                    etat["ranges"].append({"paquet": i["paquet"], "version": i["version"], "octets": i["octets"], "t": i["t"]})
        empreinte = json.dumps([etat[k] for k in etat if k not in ("progres", "disque")], sort_keys=True)
        t = self.horloge()
        # fin d'un telechargement : etat renvoye tout de suite (le site libere la place du pilote dans sa file d'attente)
        if self._progres_envoye and not self.progres:
            force = True
        if not force and empreinte == self._empreinte_rapport and t - self._dernier_rapport < RAPPORT_S:
            return None
        try:
            r = self._post({"action": "secteurs_etat", "etat": etat}, timeout=20)
            if r.status_code == 200:
                self._empreinte_rapport = empreinte
                self._dernier_rapport = t
                self._progres_envoye = bool(self.progres)
            return r.status_code
        except Exception:
            return None

    def _marge(self):
        try:
            return int(float((self.plan or {}).get("marge_go") or MARGE_GO_DEFAUT) * GO)
        except Exception:
            return MARGE_GO_DEFAUT * GO

    def _rapport_progres(self, paquet, recu, total):
        self.progres = {"paquet": paquet, "recu": int(recu), "total": int(total)}
        t = self.horloge()
        if t - self._dernier_progres >= RAPPORT_PROGRES_S:
            self._dernier_progres = t
            self.rapport(force=True)

    # ------------------------------------------------------------------ rangement et effacement (regles fixes)
    def ranger(self, com, racine, paquet, e):
        """Community\\<paquet> -> ranges\\<t>_<paquet> (paquet du systeme) ou ranges\\_a_la_main\\<t>_<paquet> (pose a la main).
        Renommage sur le meme disque ; sinon copie verifiee puis retrait de Community."""
        self.verifier_simulateur(force=True)
        src = os.path.join(com, paquet)
        if not RE_PAQUET.match(paquet) or not vrai_dossier(src) or os.path.basename(os.path.normpath(com)).lower() != "community":
            raise ErreurSecteur("rangement refusé pour " + paquet)
        info = lire_paquet(src)
        memo = self._memo_com(e, com)["installes"]
        a_la_main = not (info["repere"] or paquet in memo)
        base = os.path.join(racine, "ranges", NOM_A_LA_MAIN) if a_la_main else os.path.join(racine, "ranges")
        t = int(self.horloge())
        dest = os.path.join(base, "%d_%s" % (t, paquet))
        while os.path.exists(dest):
            t += 1
            dest = os.path.join(base, "%d_%s" % (t, paquet))
        try:
            os.rename(src, dest)
        except OSError:
            tmp = dest + ".copie"
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.copytree(src, tmp)
            if info["complet"]:
                controler_paquet(tmp)
            os.rename(tmp, dest)
            shutil.rmtree(src)
        memo.pop(paquet, None)
        self.sauver_etat(e)
        if a_la_main:
            self.dire("📦 Décors : paquet posé à la main %s mis de côté dans %s (jamais effacé par le traqueur)." % (paquet, base))
        else:
            self.dire("📦 Décors : %s rangé (récupérable sans téléchargement pendant %d jours)." % (paquet, self._jours()))
        return dest

    def _jours(self):
        try:
            return int((self.plan or {}).get("rangement_jours") or RANGEMENT_JOURS_DEFAUT)
        except Exception:
            return RANGEMENT_JOURS_DEFAUT

    def effacer_range(self, racine, dossier):
        """Seul effacement du module : un dossier ranges\\<t>_<paquet> (nom verifie, vrai dossier, juste sous ranges de la
        racine des decors). Jamais _a_la_main, jamais Community, jamais autre chose."""
        base = os.path.join(racine, "ranges")
        if _norm(os.path.dirname(dossier)) != _norm(base) or not RE_RANGE.match(os.path.basename(dossier)):
            raise ErreurSecteur("effacement refusé : " + dossier)
        if not vrai_dossier(dossier) or est_lien(base) or est_lien(racine):
            raise ErreurSecteur("effacement refusé (lien) : " + dossier)
        if os.path.basename(os.path.normpath(racine)).lower() != NOM_RACINE.lower() and _norm(racine) != _norm(self.racine_secours):
            raise ErreurSecteur("effacement refusé (dossier inattendu) : " + racine)
        shutil.rmtree(dossier)

    def purger(self, racine, jours=None, tout=False, besoin=0, libre=None, garder=None):
        """Efface les decors ranges : tous (Liberer la place), ou plus vieux que « jours », ou les plus anciens jusqu'a liberer
        « besoin » octets (place qui manque pour un secteur choisi). Renvoie les octets liberes."""
        jours = self._jours() if jours is None else jours
        libere = 0
        for i in self.ranges(racine):
            if garder and (i["paquet"], i["version"]) == garder:
                continue
            vieux = self.horloge() - i["t"] > jours * 86400
            if tout or vieux or (besoin and libere < besoin):
                self.effacer_range(racine, i["dossier"])
                libere += i["octets"]
        return libere

    def nettoyer_travail(self, racine, paquets_voulus):
        """Extraction inachevee (traqueur coupe) effacee ; .part et .zip qui ne servent plus effaces."""
        tel = os.path.join(racine, "telechargements")
        ext = os.path.join(tel, "extraction")
        if vrai_dossier(ext):
            shutil.rmtree(ext)
        for n in os.listdir(tel):
            f = os.path.join(tel, n)
            m = re.match(r"^(aeroclubmanager-scene-[A-Za-z0-9-]+)-v(\d+)\.zip(\.part)?$", n)
            if m and os.path.isfile(f) and (m.group(1), int(m.group(2))) not in paquets_voulus:
                os.remove(f)

    def reparer_incomplets(self, com, racine, e):
        """Paquet du systeme laisse sans manifest.json par une copie coupee : range (il sera refait)."""
        for p, i in self.inventaire(com, e).items():
            if i["repere"] and not i["complet"]:
                self.ranger(com, racine, p, e)

    # ------------------------------------------------------------------ telechargement, controle, installation
    def telecharger(self, racine, g):
        paquet, version = g["paquet"], int(g["version"])
        tel = os.path.join(racine, "telechargements")
        final = os.path.join(tel, "%s-v%d.zip" % (paquet, version))
        part = final + ".part"
        if os.path.isfile(final) and os.path.getsize(final) == int(g.get("taille_zip") or -1) and sha256_fichier(final) == g.get("sha256"):
            return final
        lien = self.demander_lien(paquet, version)
        taille, sha = int(lien["taille"]), lien["sha256"]
        nouveaux_liens = 0
        for _essai in range(6):
            self.verifier_simulateur()
            deb = os.path.getsize(part) if os.path.isfile(part) else 0
            if deb > taille:
                os.remove(part)
                deb = 0
            if deb == taille:
                break
            entetes = {"Range": "bytes=%d-" % deb} if deb else {}
            try:
                with self.rq.get(lien["url"], headers=entetes, stream=True, timeout=(20, 120)) as r:
                    if r.status_code in (401, 403, 404, 410):
                        nouveaux_liens += 1
                        if nouveaux_liens > 2:
                            raise ErreurSecteur("lien de téléchargement refusé (HTTP %d)" % r.status_code)
                        lien = self.demander_lien(paquet, version)
                        continue
                    if r.status_code == 416:
                        os.remove(part)
                        continue
                    if r.status_code == 206 and deb:
                        cr = r.headers.get("Content-Range") or ""
                        if not cr.startswith("bytes %d-" % deb):
                            os.remove(part)
                            continue
                        mode = "ab"
                    elif r.status_code == 200:
                        mode, deb = "wb", 0
                    else:
                        raise ErreurSecteur("téléchargement refusé (HTTP %d)" % r.status_code)
                    recu = deb
                    with open(part, mode) as f:
                        for bloc in r.iter_content(chunk_size=MO):
                            if not bloc:
                                continue
                            f.write(bloc)
                            recu += len(bloc)
                            if recu > taille:
                                break
                            self._rapport_progres(paquet, recu, taille)
                            self.verifier_simulateur()
            except (Interrompu, ErreurSecteur, Attente, Replan):
                raise
            except Exception:
                continue   # coupure : reprise depuis la taille du .part
        if not os.path.isfile(part) or os.path.getsize(part) != taille:
            raise ErreurSecteur("téléchargement inachevé (nouvel essai plus tard)")
        if sha256_fichier(part) != sha:
            os.remove(part)
            raise ErreurSecteur("empreinte fausse : fichier effacé, il sera retéléchargé")
        os.replace(part, final)
        return final

    def extraire(self, racine, zipf, g):
        paquet, version = g["paquet"], int(g["version"])
        ext = os.path.join(racine, "telechargements", "extraction")
        if vrai_dossier(ext):
            shutil.rmtree(ext)
        os.makedirs(ext)
        with zipfile.ZipFile(zipf) as z:
            infos = z.infolist()
            total = sum(i.file_size for i in infos)
            ti = int(g.get("taille_installee") or 0)
            if ti and total > ti * 1.2 + 50 * MO:
                raise ErreurSecteur("taille décompressée anormale")
            if int(g.get("fichiers") or 0) and len(infos) > int(g["fichiers"]) + 10:
                raise ErreurSecteur("nombre de fichiers anormal")
            for i in infos:
                n = i.filename
                if (not n.startswith(paquet + "/") or n.startswith("/") or "\\" in n or ":" in n or ".." in n.split("/")
                        or (i.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ErreurSecteur("contenu inattendu dans le zip : " + n[:80])
            self.verifier_simulateur()
            z.extractall(ext)
        src = os.path.join(ext, paquet)
        info = lire_paquet(src)
        if est_saison(paquet):
            if not info["repere"] or info["version"] != version or not str(info["code"] or "").startswith("saison-"):
                raise ErreurSecteur("repère acm_secteur.json du paquet de saison absent ou d'une autre version")
        elif paquet != PAQUET_MODELES:
            if not info["repere"] or info["version"] != version:
                raise ErreurSecteur("repère acm_secteur.json absent ou d'une autre version")
            if not os.path.isfile(os.path.join(src, "MENTIONS_OSM.txt")):
                raise ErreurSecteur("mentions OpenStreetMap absentes du paquet")
        elif info["version"] != version:
            raise ErreurSecteur("bibliothèque de modèles d'une autre version")
        controler_paquet(src, remettre_dates=True)
        return src

    def copie_sure(self, src, cible):
        """Copie vers un autre disque : tout sauf manifest.json, puis layout.json, puis manifest.json en dernier (sans
        manifest.json, le simulateur ignore le dossier ; une copie coupee est reparee au prochain passage)."""
        os.makedirs(cible)
        for dossier, _s, fichiers in os.walk(src):
            rel = os.path.relpath(dossier, src)
            os.makedirs(os.path.join(cible, rel), exist_ok=True)
            for f in fichiers:
                if rel == "." and f in ("manifest.json", "layout.json"):
                    continue
                shutil.copy2(os.path.join(dossier, f), os.path.join(cible, rel, f))
        shutil.copy2(os.path.join(src, "layout.json"), os.path.join(cible, "layout.json"))
        shutil.copy2(os.path.join(src, "manifest.json"), os.path.join(cible, "manifest.json"))
        shutil.rmtree(src, ignore_errors=True)

    def installer(self, com, racine, src, paquet, version, sha, e):
        self.verifier_simulateur(force=True)
        cible = os.path.join(com, paquet)
        if os.path.lexists(cible):
            self.ranger(com, racine, paquet, e)
        try:
            os.rename(src, cible)
        except OSError:
            self.copie_sure(src, cible)
        controler_paquet(cible)
        i = lire_paquet(cible)
        self._memo_com(e, com)["installes"][paquet] = {"version": version, "sha256": sha, "octets": i["octets"], "t": int(self.horloge())}
        self.sauver_etat(e)

    def remettre(self, com, racine, r, g, e):
        """Secteur range a la bonne version : remis dans Community sans telechargement."""
        controler_paquet(r["dossier"])
        self.verifier_simulateur(force=True)
        cible = os.path.join(com, g["paquet"])
        if os.path.lexists(cible):
            self.ranger(com, racine, g["paquet"], e)
        try:
            os.rename(r["dossier"], cible)
        except OSError:
            tmp = r["dossier"] + ".copie"
            shutil.copytree(r["dossier"], tmp)
            self.copie_sure(tmp, cible)
            self.effacer_range(racine, r["dossier"])
        self._memo_com(e, com)["installes"][g["paquet"]] = {"version": int(g["version"]), "sha256": g.get("sha256"), "octets": r["octets"],
                                                           "t": int(self.horloge())}
        self.sauver_etat(e)

    def poser(self, com, racine, g, e, rang, nombre):
        """Un paquet (secteur ou bibliotheque) a la version du plan : remis depuis les ranges, ou telecharge et installe."""
        paquet, version = g["paquet"], int(g["version"])
        nom = g.get("nom") or ("bibliothèque de modèles" if paquet == PAQUET_MODELES else paquet)
        for r in self.ranges(racine):
            if r["paquet"] == paquet and r["version"] == version and r["complet"]:
                self.action = "Remise en place de %s (%d/%d)" % (nom, rang, nombre)
                try:
                    self.remettre(com, racine, r, g, e)
                    self.dire("✅ Décors : %s remis en place depuis les décors rangés (sans téléchargement)." % nom)
                    return
                except ErreurSecteur:
                    break
        tz, ti = int(g.get("taille_zip") or 0), int(g.get("taille_installee") or 0)
        part = os.path.join(racine, "telechargements", "%s-v%d.zip.part" % (paquet, version))
        deja = os.path.getsize(part) if os.path.isfile(part) else 0
        besoin = max(0, tz - deja) + ti + self._marge()
        libre = self._libre(com, racine)
        if libre is not None and libre < besoin:
            # la place des decors ranges sert d'abord aux secteurs choisis (les plus anciens effaces d'abord)
            self.purger(racine, besoin=besoin - libre, garder=(paquet, version))
            libre = self._libre(com, racine)
            if libre is not None and libre < besoin:
                raise ErreurSecteur("Pas assez de place pour %s : il faut %s libres (marge de %s comprise), %s disponibles"
                                    % (nom, octets_txt(besoin), octets_txt(self._marge()), octets_txt(libre)))
        self.action = "Téléchargement de %s (%d/%d, %s)" % (nom, rang, nombre, octets_txt(tz))
        self.dire("🗺️ Décors : téléchargement de %s (%d/%d, %s)..." % (nom, rang, nombre, octets_txt(tz)))
        self._dernier_progres = 0.0
        zipf = self.telecharger(racine, g)
        self.progres = None
        self.action = "Installation de %s (%d/%d)" % (nom, rang, nombre)
        src = self.extraire(racine, zipf, g)
        self.installer(com, racine, src, paquet, version, g.get("sha256"), e)
        os.remove(zipf)
        shutil.rmtree(os.path.join(racine, "telechargements", "extraction"), ignore_errors=True)
        self.dire("✅ Décors : %s installé (visible au prochain démarrage du simulateur)." % nom)

    # ------------------------------------------------------------------ application du plan
    def travail(self, plan, com, e):
        """Ce qu'il reste a faire (liste vide : PC conforme au choix)."""
        racine = (e["communautes"].get(com) or {}).get("racine")
        inv = self.inventaire(com, e)
        garder = {g["paquet"]: g for g in plan.get("garder") or [] if RE_PAQUET.match(str(g.get("paquet") or ""))}
        inconnus = set(plan.get("inconnus") or [])
        t = []
        if int(plan.get("liberer_rev") or 0) > int(e.get("liberer_fait") or 0):
            t.append(("liberer", None))
        if racine and os.path.isdir(racine):
            for r in self.ranges(racine):
                if self.horloge() - r["t"] > self._jours() * 86400:
                    t.append(("purger", r["paquet"]))
                    break
        for p, i in inv.items():
            if p == PAQUET_MODELES or est_saison(p) or not i["gere"] or p in garder or (i["code"] and i["code"] in inconnus):
                continue
            t.append(("ranger", p))
        m, gs = self.modeles_et_saison(plan)
        # v32 : paquet de la saison du mois (pose AVANT la bibliotheque sans saisonniers) ; tout autre paquet de saison du systeme
        # est range APRES (« ranger_saison ») : jamais deux definitions du meme modele une fois le travail fini
        if garder and gs:
            si = inv.get(gs["paquet"])
            if not si or si["version"] != int(gs["version"]) or not si["complet"]:
                t.append(("poser", gs["paquet"]))
        for p, i in inv.items():
            if est_saison(p) and i["gere"] and not (garder and gs and p == gs["paquet"]) and (garder or not inconnus):
                t.append(("ranger_saison", p))
        if garder and isinstance(m, dict) and m.get("paquet") == PAQUET_MODELES:
            mi = inv.get(PAQUET_MODELES)
            if not mi or mi["version"] != int(m.get("version") or 0) or not mi["complet"]:
                t.append(("poser", PAQUET_MODELES))
        elif not garder and not inconnus and PAQUET_MODELES in inv and inv[PAQUET_MODELES]["gere"]:
            t.append(("ranger", PAQUET_MODELES))
        for p, g in garder.items():
            i = inv.get(p)
            if not i or i["version"] != int(g.get("version") or 0) or not i["complet"]:
                t.append(("poser", p))
        return t

    def mois_des_decors(self, plan):
        """v33 (09/12/2026) : mois qui choisit la saison des decors. Par defaut le mois de la DATE DU SIMULATEUR du dernier vol
        (date_simulateur.json, ecrit par le traqueur pendant le vol, moins de 60 jours) ; le simulateur ne relit pas ses paquets
        pendant une session : la saison suit donc la date choisie au prochain demarrage. Plan « saison.suivre » = "pc" : mois du PC."""
        pc = time.localtime(self.horloge()).tm_mon
        s = (plan or {}).get("saison") if isinstance((plan or {}).get("saison"), dict) else {}
        if str(s.get("suivre") or "simulateur") == "pc":
            return pc
        try:
            with open(os.path.join(os.path.dirname(self.fichier_etat), "date_simulateur.json"), encoding="utf-8") as f:
                d = json.load(f)
            if 1 <= int(d["mois"]) <= 12 and self.horloge() - float(d["vu"]) < 60 * 86400:
                return int(d["mois"])
        except Exception:
            pass
        return pc

    def modeles_et_saison(self, plan):
        return modeles_et_saison(plan or {}, self.mois_des_decors(plan))

    def appliquer(self, plan):
        """Applique le plan, simulateur ferme. True : PC conforme ; False : erreurs (nouvel essai plus tard) ;
        None : rien fait (simulateur ouvert ou interrompu)."""
        with self.verrou:
            self.plan = plan
            com = self.communaute()
            if not com or not os.path.isdir(com):
                self.erreurs = ["Dossier Community du simulateur 2024 introuvable"]
                return False
            if self.msfs_ouvert():
                return None
            e = self.etat()
            erreurs = []
            interrompu = False
            try:
                racine = self.racine_pour(com, e)
                self.sauver_etat(e)
                garder = [g for g in plan.get("garder") or [] if RE_PAQUET.match(str(g.get("paquet") or "")) and g["paquet"] != PAQUET_MODELES]
                voulus = set((g["paquet"], int(g["version"])) for g in garder)
                m, gs = self.modeles_et_saison(plan)
                if m:
                    voulus.add((PAQUET_MODELES, int(m.get("version") or 0)))
                if gs:
                    voulus.add((gs["paquet"], int(gs["version"])))
                self.nettoyer_travail(racine, voulus)
                self.reparer_incomplets(com, racine, e)
                # 1. « Liberer la place » demande dans la tablette : tous les decors ranges effaces
                lr = int(plan.get("liberer_rev") or 0)
                if lr > int(e.get("liberer_fait") or 0):
                    n = self.purger(racine, tout=True)
                    e = self.etat()
                    e["liberer_fait"] = lr
                    self.sauver_etat(e)
                    self.dire("🧹 Décors : décors rangés effacés à votre demande (%s libérés)." % octets_txt(n))
                # 2. ranges de plus de 14 jours effaces
                self.purger(racine)
                # 3. secteurs decoches ranges
                for quoi, p in self.travail(plan, com, e):
                    if quoi == "ranger":
                        self.action = "Rangement de " + p
                        self.ranger(com, racine, p, e)
                # 4. bibliotheque de modeles d'abord (sans elle, les secteurs n'affichent rien), puis les secteurs choisis
                a_poser = [p for quoi, p in self.travail(plan, com, e) if quoi == "poser"]
                par_paquet = dict((g["paquet"], g) for g in garder)
                if m:
                    par_paquet[PAQUET_MODELES] = dict(m, nom="bibliothèque de modèles")
                if gs:
                    par_paquet[gs["paquet"]] = gs
                a_poser.sort(key=lambda p: 0 if est_saison(p) else 1 if p == PAQUET_MODELES else 2)
                for k, p in enumerate(a_poser):
                    try:
                        self.poser(com, racine, par_paquet[p], e, k + 1, len(a_poser))
                    except ErreurSecteur as x:
                        erreurs.append("%s : %s" % (par_paquet[p].get("nom") or p, x))
                        self.dire("⚠️ Décors : %s : %s" % (par_paquet[p].get("nom") or p, x), une_fois=True)
                        if p == PAQUET_MODELES:
                            erreurs.append("Secteurs en attente de la bibliothèque de modèles")
                            break
                        if est_saison(p):
                            erreurs.append("Bibliothèque et secteurs en attente des décors de saison")
                            break
                # 5. v32 : anciens paquets de saison (autre saison, ou plan sans saison) ranges APRES la pose
                if not erreurs:
                    for quoi, p in self.travail(plan, com, e):
                        if quoi == "ranger_saison":
                            self.action = "Rangement de " + p
                            self.ranger(com, racine, p, e)
            except Interrompu:
                interrompu = True
                self.action = "Simulateur ouvert : téléchargement suspendu, reprise à sa fermeture"
                self.dire("⏸️ Décors : simulateur ouvert, travail suspendu (reprise à sa fermeture, rien n'est perdu).", une_fois=True)
            except (Attente, Replan):
                raise
            except ErreurSecteur as x:
                erreurs.append(str(x))
            except Exception as x:
                erreurs.append("erreur inattendue : %s" % x)
            finally:
                self.progres = None
            if interrompu:
                return None
            e = self.etat()
            reste = [t for t in self.travail(plan, com, e) if t[0] in ("poser", "ranger", "liberer", "ranger_saison")]
            self.erreurs = erreurs[:6]
            if not erreurs and not reste:
                e["rev_appliquee"] = int(plan.get("rev") or 0)
                self.sauver_etat(e)
                n = len(plan.get("garder") or [])
                self.action = "Décors à jour : %d secteur%s installé%s" % (n, "s" if n > 1 else "", "s" if n > 1 else "")
                return True
            if not erreurs:
                self.erreurs = ["travail inachevé : nouvel essai plus tard"]
            self.action = "Décors incomplets : nouvel essai automatique"
            return False

    # ------------------------------------------------------------------ fil du traqueur
    def cycle(self):
        """Un passage (toutes les minutes) : plan relu si besoin, travail fait simulateur ferme, etat renvoye."""
        t = self.horloge()
        ouvert = self.msfs_ouvert()
        if t >= self._prochain_plan:
            plan = self.lire_plan()
            if plan is None:
                self._prochain_plan = t + PLAN_FERME_S
            elif not plan.get("autorise"):
                self.autorise = False
                self.plan = None
                self._prochain_plan = t + NON_AUTORISE_S
                return "non_autorise"
            else:
                self.autorise = True
                self.plan = plan
                self._prochain_plan = t + (PLAN_OUVERT_S if ouvert else PLAN_FERME_S)
        if not self.autorise or not self.plan:
            return "rien"
        com = self.communaute()
        resultat = "rien"
        if ouvert:
            if com and os.path.isdir(com) and self.travail(self.plan, com, self.etat()):
                self.action = "Simulateur ouvert : le choix sera appliqué à sa fermeture"
        elif t >= self._prochain_essai and com and os.path.isdir(com):
            if self.travail(self.plan, com, self.etat()):
                try:
                    ok = self.appliquer(self.plan)
                except Attente as a:
                    ok = False
                    self._prochain_essai = self.horloge() + a.secondes
                    self.action = "En file d'attente du site : nouvel essai dans %d min" % max(1, a.secondes // 60)
                except Replan:
                    ok = False
                    self._prochain_plan = 0.0
                if ok is True:
                    self._echecs = 0
                    resultat = "applique"
                elif ok is False:
                    self._echecs += 1
                    if self._prochain_essai <= self.horloge():
                        self._prochain_essai = self.horloge() + min(3600, 120 * 2 ** min(self._echecs - 1, 5))
                    resultat = "echec"
                else:
                    resultat = "suspendu"
                self._prochain_plan = min(self._prochain_plan, self.horloge() + 60)
            else:
                e = self.etat()
                if int(e.get("rev_appliquee") or 0) != int(self.plan.get("rev") or 0):
                    e["rev_appliquee"] = int(self.plan.get("rev") or 0)
                    self.sauver_etat(e)
                self.erreurs = []
                n = len(self.plan.get("garder") or [])
                self.action = ("Décors à jour : %d secteur%s installé%s" % (n, "s" if n > 1 else "", "s" if n > 1 else "")) if n else ""
        self.rapport(com)
        return resultat

    def boucle(self):
        while not self.arret.is_set():
            try:
                self.cycle()
            except Exception as x:
                self.dire("⚠️ Décors par secteurs : %s (nouvel essai dans quelques minutes)." % x, une_fois=True)
            self.arret.wait(PAS_FIL_S)

    def demarrer(self):
        self.fil = threading.Thread(target=self.boucle, name="acm_secteurs", daemon=True)
        self.fil.start()
        return self.fil


# ---------------------------------------------------------------------- desinstallation
def desinstaller(dossier_app, journal=print):
    """Desinstalleur : retire de Community les decors installes par ce traqueur (liste secteurs_etat.json, repere du systeme
    verifie), puis le dossier AeroClubManager-secteurs (ranges et telechargements). Les paquets poses a la main restent dans
    Community ; ceux mis de cote dans _a_la_main sont remis dans Community s'il n'y en a pas d'autre du meme nom."""
    bilan = {"retires": [], "echecs": [], "racines": []}
    e = lire_json(os.path.join(dossier_app, FICHIER_ETAT), {})
    if not isinstance(e, dict) or not isinstance(e.get("communautes"), dict):
        return bilan
    for com, x in e["communautes"].items():
        if not isinstance(com, str) or not isinstance(x, dict) or os.path.basename(os.path.normpath(com)).lower() != "community" or est_lien(com):
            continue
        for p in list((x.get("installes") or {}).keys()):
            d = os.path.join(com, str(p))
            if not RE_PAQUET.match(str(p)) or not vrai_dossier(d) or not os.path.isfile(os.path.join(d, "manifest.json")):
                continue
            i = lire_paquet(d)
            if not i["repere"] and p != PAQUET_MODELES:
                continue
            try:
                shutil.rmtree(d)
                bilan["retires"].append(d)
                journal("Décors retirés : %s" % d)
            except Exception as err:
                bilan["echecs"].append(d)
                journal("Impossible de retirer %s (%s) : fermez le simulateur puis supprimez-le à la main." % (d, err))
        r = x.get("racine")
        if not isinstance(r, str) or not vrai_dossier(r):
            continue
        nom = os.path.basename(os.path.normpath(r)).lower()
        if nom not in (NOM_RACINE.lower(), "secteurs"):
            continue
        main = os.path.join(r, "ranges", NOM_A_LA_MAIN)
        if vrai_dossier(main):
            for n in sorted(os.listdir(main)):
                m = RE_RANGE.match(n)
                if m and vrai_dossier(os.path.join(main, n)) and not os.path.exists(os.path.join(com, m.group(2))):
                    try:
                        os.rename(os.path.join(main, n), os.path.join(com, m.group(2)))
                        journal("Paquet posé à la main remis dans Community : %s" % m.group(2))
                    except Exception:
                        pass
        try:
            restes = os.listdir(main) if vrai_dossier(main) else []
            for sous in ("telechargements", "ranges"):
                s = os.path.join(r, sous)
                if not vrai_dossier(s):
                    continue
                for n in os.listdir(s):
                    f = os.path.join(s, n)
                    if sous == "ranges" and n == NOM_A_LA_MAIN:
                        continue
                    if sous == "ranges" and not RE_RANGE.match(n):
                        continue
                    if sous == "telechargements" and not (n == "extraction" or re.match(r"^aeroclubmanager-scene-[A-Za-z0-9-]+-v\d+\.zip(\.part)?$", n)):
                        continue
                    if vrai_dossier(f):
                        shutil.rmtree(f)
                    elif os.path.isfile(f):
                        os.remove(f)
            if not restes:
                for sous in (main, os.path.join(r, "ranges"), os.path.join(r, "telechargements"), r):
                    try:
                        os.rmdir(sous)
                    except Exception:
                        pass
            bilan["racines"].append(r)
        except Exception as err:
            journal("Dossier des décors non nettoyé (%s)" % err)
    return bilan
