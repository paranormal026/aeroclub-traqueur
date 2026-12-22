# -*- coding: utf-8 -*-
"""v34 (22/12/2026) : accidents. Le simulateur annonce lui-meme un accident (evenement systeme « Crashed », sans attendre la seconde de
lecture suivante). L'accident est garde dans accident_attente.json et envoye a api_crash.php JUSQU'A la reponse « recu » du site, meme
apres un redemarrage du traqueur ou du PC. Rien n'est envoye sans evenement du simulateur. Jamais bloquant, jamais d'exception."""
import ctypes
import json
import os
import time

ID_EVENEMENT = 90081       # numero libre (la bibliotheque utilise 1 a 4, puis les evenements des pannes)
SILENCE_S = 120            # le simulateur repete parfois l'evenement : un seul accident par periode
ABANDON_S = 24 * 3600
FICHIER = "accident_attente.json"


class Accident:
    def __init__(self, dossier, envoyer, afficher=print, horloge=time.time):
        self.chemin = os.path.join(dossier, FICHIER)
        self.envoyer, self.afficher, self.horloge = envoyer, afficher, horloge
        self.dernier, self.prochain, self.essais = 0.0, 0.0, 0
        self.etat, self.vu, self.attente = {}, False, None
        try:
            with open(self.chemin, encoding="utf-8") as f:
                a = json.load(f)
            if isinstance(a, dict) and 0 <= horloge() - float(a["t"]) < ABANDON_S:
                self.attente = a
                self.dernier = float(a["t"])
        except Exception:
            pass

    def brancher(self, sim):
        """Abonne la connexion (a refaire a chaque connexion). Rend False si la bibliotheque ne le permet pas."""
        try:
            f = sim.dll.SimConnect["SimConnect_SubscribeToSystemEvent"]   # fonction a part : types a nous, ceux de la bibliotheque intacts
            f.restype = ctypes.c_long
            f.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p]
            origine = sim.handle_id_event

            def recevoir(evt):
                try:
                    if int(evt.uEventID) == ID_EVENEMENT:
                        self.vu = True   # traite dans la boucle principale, pas dans le fil de SimConnect
                        return
                except Exception:
                    pass
                origine(evt)

            sim.handle_id_event = recevoir
            return f(sim.hSimConnect, ID_EVENEMENT, b"Crashed") == 0
        except Exception:
            return False

    def noter(self, lat, lon, vs, g, agl, gs, au_sol, titre):
        """Dernier paquet complet : dit ou etait l'avion. Une fois l'accident vu, plus rien ne remplace ces valeurs."""
        if self.vu or (abs(lat) < 0.01 and abs(lon) < 0.01):
            return
        self.etat = {"lat": round(lat, 6), "lon": round(lon, 6), "vs": int(vs), "g": round(g, 2), "agl": int(agl), "gs": int(gs),
                     "sol": 1 if au_sol else 0, "titre": str(titre)[:120]}

    def maj(self):
        """A appeler a chaque tour : enregistre l'accident vu, puis l'envoie (toutes les 5 s, puis toutes les minutes)."""
        t = self.horloge()
        try:
            if self.vu:
                self.vu = False
                if self.etat and t - self.dernier >= SILENCE_S:
                    self.dernier = t
                    self.attente = dict(self.etat, t=t)
                    self.prochain, self.essais = 0.0, 0
                    self._ecrire()
                    self.afficher("\n💥 Accident signalé par le simulateur.")
            if not self.attente:
                return
            age = t - self.attente["t"]
            if age > ABANDON_S:
                self._oublier()
                return
            if t < self.prochain:
                return
            self.essais += 1
            self.prochain = t + (5 if self.essais < 6 else 60)
            corps = {k: v for k, v in self.attente.items() if k != "t"}
            corps["age"] = max(0, int(age))
            r = self.envoyer(corps) or {}
            if r.get("recu"):
                self._oublier()
                if r.get("message"):
                    self.afficher("   " + str(r["message"]))
        except Exception:
            pass

    def _ecrire(self):
        try:
            with open(self.chemin + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.attente, f)
            os.replace(self.chemin + ".tmp", self.chemin)
        except Exception:
            pass

    def _oublier(self):
        self.attente = None
        try:
            os.remove(self.chemin)
        except OSError:
            pass
