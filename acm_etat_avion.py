# -*- coding: utf-8 -*-
"""Traqueur v39 (30/12/2026) : « Je retrouve mon avion comme je l'ai laissé ».

Le site (api_tracker.php, clé « etat_avion ») dit : quel avion du hangar est choisi (id, immat), son essence (pct, qui fait foi), le
réglage du pilote (mode : toujours / demander / jamais), s'il est partagé, si une mission interdit d'y toucher (bloque) et, quand le
pilote a répondu sur la tablette, son ordre {n, quoi : tout | place | non}. Sans cette clé (site ancien, fonction coupée) : rien.

La lecture et l'écriture dans le simulateur sont faites par AcmAvion.exe (services au sol), lancé à la demande ; ce module décide QUAND :
  - avion rangé (au sol, à l'arrêt, moteur coupé) APRÈS avoir servi : AcmAvion --suivre note son état dans etat_avion/<clé>.json ;
  - vol chargé avec le même avion (même appareil du hangar ET même titre), au même endroit (3 km), moteur coupé, à l'arrêt : l'état est
    remis tout de suite (toujours), après accord (demander) ou pas du tout (jamais) ;
  - une seule fois par chargement ; jamais en vol, en roulant, moteur tournant, pendant un entraînement ou une mission ;
  - avion parti depuis sans avoir été rangé (vol arrêté en route, moteur jamais coupé) : état inconnu, rien n'est remis.
"""
import hashlib
import json
import os
import re
import subprocess
import time

EXE = "AcmAvion.exe"
STABLE_S = 6.0            # à l'arrêt depuis ce temps après un chargement avant de proposer
RANGE_S = 5.0             # à l'arrêt moteur coupé depuis ce temps après un vol avant de noter
FICTIF_S = 3.0            # position fictive (menus) plus longue : nouveau chargement
SAUT_KM = 2.0
PLACE_KM = 3.0            # même terrain
PLACE_MIN_M = 5.0
ORDRE_MAX_S = 90          # une réponse plus vieille ne compte plus
REMETTRE_MAX_S = 60
MESSAGE_S = 300


def distance_km(la1, lo1, la2, lo2):
    from math import asin, cos, radians, sin, sqrt
    a = sin(radians(la2 - la1) / 2) ** 2 + cos(radians(la1)) * cos(radians(la2)) * sin(radians(lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * asin(min(1.0, sqrt(a)))


class Lanceur:
    """Lance AcmAvion.exe (sans fenêtre). N'arrête jamais que le processus qu'il a lancé."""

    def __init__(self, dossier_sol, popen=None):
        self.dossier = dossier_sol
        self.exe = os.path.join(dossier_sol, EXE)
        self.popen = popen or (lambda args: subprocess.Popen(args, cwd=self.dossier, creationflags=0x08000000))

    def present(self):
        return os.path.isfile(self.exe)

    def lancer(self, *args):
        try:
            return self.popen([self.exe] + [str(a) for a in args])
        except Exception:
            return None

    @staticmethod
    def arreter(proc):
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
        except Exception:
            pass


def lire_json(chemin):
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def ecrire_json(chemin, d):
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, chemin)


class EtatAvion:
    def __init__(self, dossier, dossier_sol, journal=print, horloge=time.time, lanceur=None):
        self.dossier = os.path.join(dossier, "etat_avion")
        self.lanceur = lanceur or Lanceur(dossier_sol)
        self.journal, self.horloge = journal, horloge
        self.index = lire_json(os.path.join(self.dossier, "index.json")) or {}   # clé -> {t, sorti, immat, titre}
        self.phase = "attente"       # attente (chargement) | compare | propose | remet | repos | vol | range
        self.pos = None
        self.titre = ""
        self.fictif_t = None
        self.stable_t = None
        self.cle = None              # avion du vol en cours
        self.site, self.site_t = None, 0.0   # dernière consigne du site
        self.suivi = None
        self.suivi_t = 0.0
        self.action = None           # (processus, fichier résultat, heure)
        self.proposition = None
        self.dernier_ordre = 0
        self.message = None          # (heure, texte)

    # ------------------------------------------------------------------ fichiers
    @staticmethod
    def cle_de(site, titre):
        return "%d_%s" % (int(site["id"]), hashlib.md5(titre.encode("utf-8")).hexdigest()[:10])

    def fichier(self, cle):
        return os.path.join(self.dossier, "avion_%s.json" % re.sub(r"[^0-9a-f_]", "", cle))

    def _noter_index(self, cle, **champs):
        e = self.index.setdefault(cle, {})
        if all(e.get(k) == v for k, v in champs.items()):
            return
        e.update(champs)
        try:
            os.makedirs(self.dossier, exist_ok=True)
            if len(self.index) > 60:                       # les plus anciens d'abord
                for k in sorted(self.index, key=lambda k: self.index[k].get("t", 0))[:-60]:
                    del self.index[k]
                    try:
                        os.remove(self.fichier(k))
                    except OSError:
                        pass
            ecrire_json(os.path.join(self.dossier, "index.json"), self.index)
        except Exception:
            pass

    def _dire(self, texte):
        self.message = (self.horloge(), texte)
        self.journal("🅿️ " + texte)

    # ------------------------------------------------------------------ envoyé au site avec chaque paquet
    def telemetrie(self):
        d = {}
        if self.phase == "propose" and self.proposition:
            d["prop"] = self.proposition
        if self.phase == "remet":
            d["encours"] = 1
        if self.message and self.horloge() - self.message[0] < MESSAGE_S:
            d["msg"] = self.message[1]
        return {"etat_avion": d} if d else {}

    # ------------------------------------------------------------------ à chaque tour
    def maj(self, c, site):
        """c : t, lat, lon, au_sol, gs, moteur, titre, fictif, occupe (mission ou entraînement : ne toucher à rien)."""
        try:
            self._maj(c, site)
        except Exception as e:
            self.journal("⚠️ État de l'avion : %s" % e)

    def _maj(self, c, site):
        t = c["t"]
        if c["fictif"]:
            self.fictif_t = self.fictif_t or t
            return
        nouveau = self.pos is None or (self.fictif_t is not None and t - self.fictif_t >= FICTIF_S)
        self.fictif_t = None
        if self.pos and distance_km(self.pos[0], self.pos[1], c["lat"], c["lon"]) > SAUT_KM:
            nouveau = True
        if self.titre and c["titre"] and c["titre"] != self.titre:
            nouveau = True
        self.pos = (c["lat"], c["lon"])
        self.titre = c["titre"] or self.titre
        if nouveau:
            self._arreter_suivi()
            self.phase, self.stable_t, self.proposition = "attente", None, None
        if isinstance(site, dict) and site.get("id") and self.titre and self.lanceur.present():
            self.site, self.site_t = site, t
        elif self.site and (t - self.site_t > 15 or not self.lanceur.present()):   # réponse courte du site (saut, paquet ignoré) : on garde 15 s
            self.site = None
        self._suivre_action(t)
        arret = c["au_sol"] and c["gs"] < 0.5 and not c["moteur"]
        if not arret:
            self.stable_t = None
            if c["moteur"] or not c["au_sol"] or c["gs"] > 3:
                if self.phase != "vol":
                    self.phase, self.proposition = "vol", None
                    self.cle = self.cle_de(self.site, self.titre) if self.site else None
                    self._arreter_suivi()
                if self.cle is None and self.site:
                    self.cle = self.cle_de(self.site, self.titre)
                if self.cle in self.index:
                    self._noter_index(self.cle, sorti=1)     # l'état noté n'est plus celui de l'avion
            return
        self.stable_t = self.stable_t or t
        if not self.site or self.site.get("mode") == "jamais":
            self._arreter_suivi()
            if self.phase == "propose":
                self.phase, self.proposition = "repos", None
            return
        cle = self.cle_de(self.site, self.titre)
        if self.phase == "attente" and t - self.stable_t >= STABLE_S:
            self._decider(c, cle)
        elif self.phase == "propose":
            self._repondre(c, cle)
        elif self.phase == "vol" and t - self.stable_t >= RANGE_S:
            # rangé après avoir servi ; avion du hangar changé pendant le vol : on ne sait plus lequel c'est
            self.phase = "range" if self.cle == cle else "repos"
        if self.phase == "range":
            self._suivre(t, cle)

    def voler(self, c):
        """Pendant un entraînement (acm_approche.py) : l'avion sert, son état d'avant ne vaut plus ; rien d'autre n'est fait."""
        if c["fictif"]:
            self.fictif_t = self.fictif_t or c["t"]
            return
        self.pos, self.fictif_t, self.stable_t, self.proposition = (c["lat"], c["lon"]), None, None, None
        if self.phase != "vol":
            self._arreter_suivi()
            self.phase = "vol"
            if self.site and self.titre:
                self.cle = self.cle_de(self.site, self.titre)
        if self.cle in self.index:
            self._noter_index(self.cle, sorti=1)

    # ------------------------------------------------------------------ noter
    def _arreter_suivi(self):
        self.lanceur.arreter(self.suivi)
        self.suivi = None

    def _suivre(self, t, cle):
        if self.cle != cle:                                   # autre avion choisi dans le hangar pendant l'arrêt
            self._arreter_suivi()
            self.phase = "repos"
            return
        f = self.fichier(cle)
        if self.suivi is not None and self.suivi.poll() == 5:     # AcmAvion : vol rechargé à la même place (avion neuf)
            self.suivi, self.phase, self.stable_t = None, "attente", None
            return
        if self.suivi is None or self.suivi.poll() is not None:
            if t - self.suivi_t < 10:
                return
            self.suivi_t = t
            os.makedirs(self.dossier, exist_ok=True)
            self.suivi = self.lanceur.lancer("--suivre", f, os.getpid())
            return
        try:
            m = os.path.getmtime(f)
        except OSError:
            return
        if m >= self.suivi_t - 1 and self.index.get(cle, {}).get("tf") != int(m):
            premier = self.index.get(cle, {}).get("sorti", 1)
            self._noter_index(cle, t=int(t), tf=int(m), sorti=0, titre=self.titre, immat=str(self.site.get("immat") or ""))
            if premier:
                self._dire("Avion rangé : son état est noté, vous le retrouverez ainsi.")

    # ------------------------------------------------------------------ remettre
    def _decider(self, c, cle):
        self.phase = "repos"
        s, e, note = self.site, self.index.get(cle), lire_json(self.fichier(cle))
        if not e or not note or note.get("titre") != self.titre:
            return
        if s.get("bloque") or c.get("occupe"):
            self.journal("🅿️ État de l'avion non remis : %s." % (s.get("bloque") or "mission ou entraînement en cours"))
            return
        if e.get("sorti"):
            self.journal("🅿️ L'avion n'a pas été rangé moteur coupé au dernier vol : son état n'est pas connu, rien n'est changé.")
            return
        km = distance_km(c["lat"], c["lon"], float(note["lat"]), float(note["lon"]))
        if km > PLACE_KM:
            self.journal("🅿️ L'avion a été laissé à %d km d'ici : rien n'est changé." % round(km))
            return
        if s.get("mode") == "toujours":
            self._remettre(cle, False)
            return
        self.proposition = {"t": int(note.get("t") or 0), "m": int(round(km * 1000)), "immat": str(s.get("immat") or ""),
                            "place": 1 if km * 1000 > PLACE_MIN_M else 0, "partage": 1 if s.get("partage") else 0}
        self._remettre(cle, False, voir=True)                 # d'abord comparer : rien à changer = rien à demander

    def _repondre(self, c, cle):
        o = self.site.get("ordre")
        if self.site.get("mode") == "toujours":
            self.phase = "repos"
            self._remettre(cle, False)
            return
        if self.site.get("bloque") or c.get("occupe"):
            self.phase, self.proposition = "repos", None
            return
        if not isinstance(o, dict) or int(o.get("n") or 0) <= self.dernier_ordre or int(o.get("age") or 0) > ORDRE_MAX_S:
            return
        self.dernier_ordre = int(o["n"])
        self.phase, self.proposition = "repos", None
        if o.get("quoi") in ("tout", "place"):
            self._remettre(cle, o["quoi"] == "place")

    def _remettre(self, cle, place, voir=False):
        s = self.site
        pct = s.get("pct")
        ordre = {"etat": self.fichier(cle), "voir": bool(voir), "cabine": not s.get("partage"), "place": bool(place),
                 "essence": isinstance(pct, (int, float)) and 0 <= pct <= 100, "essence_pct": pct}
        fo, fr = os.path.join(self.dossier, "ordre.json"), os.path.join(self.dossier, "resultat.json")
        try:
            os.remove(fr)
        except OSError:
            pass
        ecrire_json(fo, ordre)
        p = self.lanceur.lancer("--remettre", fo, fr)
        if p is None:
            return
        self.phase, self.cle, self.action = "compare" if voir else "remet", cle, (p, fr, self.horloge())

    def _suivre_action(self, t):
        if not self.action:
            return
        p, fr, t0 = self.action
        if p.poll() is None and t - t0 < REMETTRE_MAX_S:
            return
        self.lanceur.arreter(p)
        self.action = None
        r = lire_json(fr) or {"ok": False, "raison": "le programme n'a pas répondu"}
        if self.phase == "compare":
            if not r.get("ok"):
                self.phase, self.proposition = "repos", None
                self.journal("🅿️ État de l'avion non comparé : %s." % (r.get("raison") or "erreur"))
            elif not r.get("a_changer") and float(r.get("essence_ecart") or 0) < 1 and not (self.proposition or {}).get("place"):
                self.phase, self.proposition, self.suivi_t = "range", None, 0.0     # l'avion est déjà comme il a été laissé
            else:
                self.phase = "propose"
                self.proposition.update(n=int(r.get("a_changer") or 0), pct=r.get("essence_avant"))
                self.journal("🅿️ Votre avion peut retrouver l'état où vous l'avez laissé : répondez dans l'onglet Escale de la tablette.")
            return
        if self.phase != "remet":                             # parti entre-temps : AcmAvion n'a rien fait moteur tournant
            return
        self.phase = "range" if r.get("ok") else "repos"
        self.suivi_t = 0.0
        e = r.get("essence") or {}
        if r.get("ok") and not r.get("remis") and r.get("place") != "remis à sa place" and abs(float(e.get("apres") or 0) - float(e.get("avant") or 0)) < 1:
            return                                            # rien n'a changé : rien à dire
        self._dire(self.phrase(r))

    @staticmethod
    def phrase(r):
        if not r.get("ok"):
            return "Avion non remis : %s." % (r.get("raison") or "erreur")
        l = []
        e = r.get("essence") or {}
        if e.get("apres") is not None:
            l.append("essence %d %%" % round(e["apres"]))
        n = len(r.get("remis") or [])
        if n:
            l.append("%d réglage%s" % (n, "s" if n > 1 else ""))
        if r.get("place") == "remis à sa place":
            l.append("à sa place")
        txt = "Vous retrouvez votre avion comme vous l'aviez laissé" + (" (%s)." % ", ".join(l) if l else ".")
        ref = r.get("refuses") or []
        if ref:
            txt += " Cet avion garde ses propres réglages pour %s." % (", ".join(ref) if len(ref) <= 4 else "une partie de son tableau de bord")
        if e and e.get("fait") is False:
            txt += " L'essence n'a pas pu être réglée : vérifiez la jauge."
        return txt
