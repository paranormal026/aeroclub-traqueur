# -*- coding: utf-8 -*-
"""Traqueur v39 (30/12/2026) : « Refaire mon approche » (entraînement, sans gain).

Principe d'isolement : tant que l'entraînement dure, tour() rend True et la boucle du traqueur s'arrête là. Le site ne reçoit NI
api_tracker.php (heures, XP, usure, pannes, distance, missions, contrôle des sauts), NI api_landing.php (atterrissage), NI api_crash.php
(accident). Seul api_entrainement.php est appelé : il ne sait rien compter. À la fin, il raccorde les statistiques du vol à la position
du moment (entrainement_lib.php, ent_reprise) pour que ni le saut, ni le temps passé, ni les posés d'entraînement n'existent.

Déroulé : demande du pilote sur la tablette -> clé « entrainement » de la réponse du site -> « debut » accepté par le site AVANT tout
mouvement -> AcmAvion.exe --approche -> nouvelles demandes par la réponse d'api_entrainement.php -> « fin ».
Fin : le pilote l'a demandée et l'avion est posé et arrêté ; ou arrêt au sol 60 s ; ou moteur coupé au sol ; ou vol quitté ; ou l'avion
s'éloigne de plus de 10 NM, ou 15 min sans nouvelle demande (le vol normal reprend alors, atterrissage non payé : le pilote est prévenu).
L'essence d'avant l'entraînement est remise à chaque replacement et à la fin : ni perte, ni facture.
"""
import json
import math
import os
import time

from acm_etat_avion import Lanceur, distance_km, ecrire_json, lire_json

REF_MAX_S = 1800          # dernier passage sur la piste : utilisable 30 min
REF_MAX_KM = 20.0
ARRET_S = 60
MOTEUR_S = 8
LOIN_KM = 18.5            # 10 NM
DUREE_MAX_S = 900
SAUT_MAX_S = 700          # AcmAvion attend la fin d'une pause au plus 10 min
ENVOI_S = 2.0
TITRES_INTERDITS = ("acm parapente", "acm delta", "acm paramoteur", "acm parachutiste")


class Entrainement:
    def __init__(self, dossier, dossier_sol, envoyer, journal=print, horloge=time.time, lanceur=None):
        self.dossier = os.path.join(dossier, "etat_avion")
        self.f_essence = os.path.join(self.dossier, "entrainement_essence.json")
        self.lanceur = lanceur or Lanceur(dossier_sol)
        self.envoyer, self.journal, self.horloge = envoyer, journal, horloge
        self.actif = False
        self.id = ""
        self.refus_id = ""
        self.ref = None           # dernier passage sur la piste : lat, lon, cap, sol_ft, ias, touche, t
        self.bas = None           # point le plus bas de l'approche en cours (remise de gaz)
        self.prec = None          # dernier paquet complet (hors entraînement ou pendant)
        self.origine = "sol"
        self.titre = ""
        self.essence = {}
        self.action = None        # (processus, fichier résultat, heure, genre)
        self.piste = None         # seuil et cap rendus par AcmAvion
        self.t_debut = self.t_approche = self.t_envoi = 0.0
        self.arret_t = self.moteur_t = self.fictif_t = None
        self.fin_voulue = False
        self.fin_etape = None     # essence en cours de remise, puis envoi au site
        self.message = ""
        self.poses = 0
        self.essais_fin = 0
        self.a_reprendre = os.path.exists(self.f_essence)     # traqueur arrêté pendant un entraînement

    # ------------------------------------------------------------------ hors entraînement
    def telemetrie(self):
        r = self.ref
        if not r or self.horloge() - r["t"] > REF_MAX_S or not self.lanceur.present():
            return {}
        return {"entr": {"touche": r["touche"], "age": int(self.horloge() - r["t"])}}

    def _observer(self, c):
        p = self.prec
        if c["cap"] is None:                                # cap illisible : ce passage ne peut pas servir
            return
        if p and not p["au_sol"] and c["au_sol"] and p["agl"] < 300 and distance_km(p["lat"], p["lon"], c["lat"], c["lon"]) < 1:
            self.ref = self._passage(c, 1, p["ias"])
            self.bas = None
        elif not c["au_sol"]:
            if self.bas and c["t"] - self.bas["t"] > 180:
                self.bas = None
            if c["agl"] < 500 and c["gs"] > 30 and (self.bas is None or c["agl"] < self.bas["agl"]) and c["vs"] < -100:
                self.bas = dict(self._passage(c, 0, c["ias"]), agl=c["agl"])
            elif self.bas and c["vs"] > 200 and c["agl"] > self.bas["agl"] + 150:      # remise de gaz
                if not self.ref or self.bas["t"] > self.ref["t"]:
                    self.ref = self.bas
                self.bas = None

    @staticmethod
    def _passage(c, touche, ias):
        return {"lat": c["lat"], "lon": c["lon"], "cap": c["cap"], "sol_ft": c["alt"] - c["agl"], "ias": ias, "touche": touche, "t": c["t"]}

    def reprendre_essence(self, c):
        """Traqueur arrêté au milieu d'un entraînement : l'essence d'avant est remise au premier arrêt au sol (2 h au plus)."""
        d = lire_json(self.f_essence)
        if not d or c["t"] - float(d.get("t", 0)) > 7200 or (c["titre"] and d.get("titre") != c["titre"]):
            self.a_reprendre = False
            self._oublier_essence()
        elif c["titre"] and c["au_sol"] and c["gs"] < 1:
            self.a_reprendre = False
            self._lancer_essence(d.get("reservoirs") or {})
            self._oublier_essence()

    def _oublier_essence(self):
        try:
            os.remove(self.f_essence)
        except OSError:
            pass

    # ------------------------------------------------------------------ demande du pilote (réponse d'api_tracker.php)
    def consigne(self, d, c, reservoirs):
        """d : {id, dist, icao: [...], age} ; reservoirs : fonction qui rend {nom: gallons}. Rend True si l'entraînement commence."""
        if self.actif or not isinstance(d, dict) or not d.get("id") or d["id"] == self.refus_id:
            return False
        r = self.ref
        non = None
        if not self.lanceur.present():
            non = "mettez à jour les services au sol"
        elif c["fictif"]:
            return False
        elif any(c["titre"].lower().startswith(x) for x in TITRES_INTERDITS):
            non = "réservé aux avions"
        elif not c["moteur"]:
            non = "moteur arrêté : démarrez-le d'abord"
        elif c.get("examen"):
            non = "un examen est en cours"
        elif not r or c["t"] - r["t"] > REF_MAX_S:
            non = "posez-vous d'abord une fois sur la piste voulue"
        elif distance_km(r["lat"], r["lon"], c["lat"], c["lon"]) > REF_MAX_KM:
            non = "la piste est trop loin"
        if non:
            self.refus_id = d["id"]
            self._envoyer({"etat": "refus", "id": d["id"], "message": non})
            self.journal("🛬 Refaire mon approche : %s." % non)
            return False
        rep = self._envoyer({"etat": "debut", "id": d["id"], "origine": "sol" if c["au_sol"] else "vol", "ref": r, "paquet": c.get("brut")})
        if not rep.get("ok"):
            self.refus_id = d["id"]                          # rien n'a bougé : le vol normal continue
            self.journal("🛬 Refaire mon approche : %s" % (rep.get("message") or "le site n'a pas répondu, rien n'a été changé."))
            return False
        self.actif, self.id, self.titre, self.origine = True, d["id"], c["titre"], "sol" if c["au_sol"] else "vol"
        self.t_debut = self.t_envoi = c["t"]
        self.fin_voulue, self.fin_etape, self.poses, self.essais_fin, self.a_reprendre = False, None, 0, 0, False
        self.arret_t = self.moteur_t = self.fictif_t = None
        try:
            self.essence = reservoirs() or {}
            if self.essence:
                os.makedirs(self.dossier, exist_ok=True)
                ecrire_json(self.f_essence, {"t": c["t"], "titre": self.titre, "reservoirs": self.essence})
        except Exception:
            self.essence = {}
        self.journal("🛬 Entraînement : rien n'est compté jusqu'à la fin (ni argent, ni heures, ni usure).")
        self._approche(c["t"], d)
        return True

    def _approche(self, t, d):
        ordre = {"dist_nm": float(d.get("dist") or 3), "icao": [str(x) for x in (d.get("icao") or [])], "ref": self.ref, "tenue_s": 8}
        if self.essence:
            ordre["essence"] = self.essence
        fo, fr = os.path.join(self.dossier, "approche.json"), os.path.join(self.dossier, "approche_resultat.json")
        os.makedirs(self.dossier, exist_ok=True)
        try:
            os.remove(fr)
        except OSError:
            pass
        ecrire_json(fo, ordre)
        p = self.lanceur.lancer("--approche", fo, fr)
        self.t_approche, self.arret_t, self.moteur_t = t, None, None
        self.fin_voulue = False
        if p is None:
            self.message = "Le programme de replacement ne s'est pas lancé."
            self.fin_voulue = True
            return
        self.action = (p, fr, t, "approche")
        self.message = "Replacement en finale à %s NM : gardez les mains sur les commandes." % (("%g" % ordre["dist_nm"]).replace(".", ","))

    def _lancer_essence(self, res):
        fo, fr = os.path.join(self.dossier, "essence.json"), os.path.join(self.dossier, "essence_resultat.json")
        try:
            os.remove(fr)
        except OSError:
            pass
        os.makedirs(self.dossier, exist_ok=True)
        ecrire_json(fo, {"reservoirs": res})
        return self.lanceur.lancer("--essence", fo, fr), fr

    def _envoyer(self, corps):
        try:
            r = self.envoyer(corps)
            return r if isinstance(r, dict) else {}
        except Exception:
            return {}

    # ------------------------------------------------------------------ à chaque tour de la boucle du traqueur
    def tour(self, c, accident=False):
        """c : t, lat, lon, alt, agl, au_sol, ias, vs, cap (deg vrais), gs, moteur, titre, fictif, examen, brut (paquet complet).
        True : entraînement en cours, la boucle ne doit rien compter ni rien envoyer."""
        if not self.actif:
            if not c["fictif"]:
                self._observer(c)
                self.prec = c
                if self.a_reprendre:
                    self.reprendre_essence(c)
            return False
        t = c["t"]
        if c["fictif"]:
            self.fictif_t = self.fictif_t or t
            if t - self.fictif_t > 1800:                     # simulateur resté dans les menus : on n'attend pas pour toujours
                self.actif = False
                self._oublier_essence()
            return self.actif
        menu = self.fictif_t is not None and t - self.fictif_t >= 3
        self.fictif_t = None
        p, self.prec = self.prec, c
        saute = p is not None and distance_km(p["lat"], p["lon"], c["lat"], c["lon"]) > 3
        en_saut = self._suivre_action(c)
        if self.fin_etape:
            return self._finir(c)
        if accident:
            self.message = "Accident d'entraînement : rien n'est compté."
            self.journal("🛬 " + self.message)
        if (menu or saute or (self.titre and c["titre"] and c["titre"] != self.titre)) and not en_saut:
            self.message = "Vol rechargé : entraînement terminé, rien n'a été compté."
            return self._debut_fin(c, False)
        if en_saut:
            self._point(c)
            return True
        # posé d'entraînement : verdict pour le pilote, sans rien enregistrer
        if p and not p["au_sol"] and c["au_sol"] and p["agl"] < 300:
            self.poses += 1
            if c["cap"] is not None:
                self.ref = self._passage(c, 1, p["ias"])
            self.message = self.verdict(c, p["vs"])
            self.journal("🛬 " + self.message)
        # fins
        if c["au_sol"] and c["gs"] < 1:
            self.arret_t = self.arret_t or t
        else:
            self.arret_t = None
        self.moteur_t = (self.moteur_t or t) if c["au_sol"] and not c["moteur"] else None
        if c["au_sol"] and c["gs"] < 5 and self.fin_voulue:
            return self._debut_fin(c, True)
        if (self.arret_t and t - self.arret_t >= ARRET_S) or (self.moteur_t and t - self.moteur_t >= MOTEUR_S):
            self.message = "Entraînement terminé : %s. Rien n'a été compté." % ("%d posé%s" % (self.poses, "s" if self.poses > 1 else "") if self.poses else "aucun posé")
            return self._debut_fin(c, True)
        loin = distance_km(self.ref["lat"], self.ref["lon"], c["lat"], c["lon"]) > LOIN_KM
        if (loin or t - self.t_approche > DUREE_MAX_S) and not c["au_sol"]:
            self.message = "Entraînement terminé en vol (%s) : votre vol compte de nouveau, mais le prochain atterrissage ne rapporte rien et ne déplace pas votre avion." % ("vous vous éloignez de la piste" if loin else "15 minutes sans nouvelle demande")
            self.journal("🛬 " + self.message)
            return self._debut_fin(c, True)
        self._point(c)
        return True

    def _suivre_action(self, c):
        """True tant que le replacement est en cours."""
        if not self.action or self.action[3] != "approche":
            return False
        p, fr, t0, _ = self.action
        if p.poll() is None and c["t"] - t0 < SAUT_MAX_S:
            return True
        self.action = None
        r = lire_json(fr) or {"ok": False, "raison": "le programme n'a pas répondu"}
        if r.get("ok"):
            if r.get("seuil"):
                self.piste = (float(r["seuil"][0]), float(r["seuil"][1]), float(r.get("piste_cap") or 0))
            self.message = "À vous ! Pente %s°, environ %d kt." % (("%.1f" % float(r.get("pente") or 3)).replace(".", ","), round(float(r.get("ias") or 0)))
        else:
            self.message = "Replacement impossible : %s." % (r.get("raison") or "erreur")
            self.fin_voulue = c["au_sol"]
        self.t_approche = c["t"]
        self.journal("🛬 " + self.message)
        return False

    def verdict(self, c, vs):
        txt = "Posé à %d ft/min" % round(vs)
        if self.piste:
            la, lo, cap = self.piste
            d = distance_km(la, lo, c["lat"], c["lon"]) * 1000
            dx = (c["lon"] - lo) * math.cos(math.radians(la))
            a = math.degrees(math.atan2(dx, c["lat"] - la)) - cap
            avant, cote = d * math.cos(math.radians(a)), d * math.sin(math.radians(a))
            if abs(cote) < 200 and -500 < avant < 6000:
                txt += ", environ %d m après le seuil" % (round(avant / 10) * 10) if avant >= 0 else ", environ %d m avant le seuil" % (round(-avant / 10) * 10)
                txt += ", sur l'axe" if abs(cote) < 3 else ", %d m à %s de l'axe" % (round(abs(cote)), "droite" if cote > 0 else "gauche")
        return txt + ". Rien n'est compté."

    # ------------------------------------------------------------------ liaison avec le site (toutes les 2 s)
    def _point(self, c):
        if c["t"] - self.t_envoi < ENVOI_S:
            return
        self.t_envoi = c["t"]
        r = self._envoyer({"etat": "encours", "id": self.id, "message": self.message, "au_sol": 1 if c["au_sol"] else 0, "poses": self.poses,
                           "saut": 1 if self.action else 0, "lat": round(c["lat"], 5), "lon": round(c["lon"], 5)})
        o = r.get("ordre")
        if not isinstance(o, dict) or not o.get("id") or o["id"] == self.id:
            return
        if self.action:
            return                                            # le replacement en cours se termine d'abord ; le site redonne l'ordre
        self.id = o["id"]
        if o.get("quoi") == "fin":
            self.fin_voulue = True
            self.message = "Fin de l'entraînement dès que vous serez posé et arrêté." if not (c["au_sol"] and c["gs"] < 5) else self.message
        elif not c["moteur"]:
            self.message = "Moteur arrêté : démarrez-le pour refaire une approche."
        else:
            self._approche(c["t"], o)

    # ------------------------------------------------------------------ fin
    def _debut_fin(self, c, essence):
        p, fr = (None, None)
        if essence and self.essence:
            p, fr = self._lancer_essence(self.essence)
        self._oublier_essence()
        self.fin_etape = (c["t"], p)
        return self._finir(c)

    def _finir(self, c):
        t0, p = self.fin_etape
        if p is not None and p.poll() is None and c["t"] - t0 < 12:
            return True                                       # essence en cours de remise : le vol normal attend
        r = self._envoyer({"etat": "fin", "id": self.id, "origine": self.origine, "message": self.message, "paquet": c.get("brut")})
        self.essais_fin += 1
        if not r.get("ok") and self.essais_fin < 5:
            return True
        # site injoignable : le prochain paquet normal ferme lui-même l'entraînement côté site (ent_avant_paquet)
        self.actif, self.fin_etape, self.action, self.piste = False, None, None, None
        self.prec = c
        self.journal("🛬 Fin de l'entraînement : votre vol compte de nouveau normalement.")
        return True
