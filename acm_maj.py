# -*- coding: utf-8 -*-
"""v38 : le traqueur se met a jour tout seul, pour de vrai.

26/12 : jusqu'a la v37, un petit fichier .bat attendait 2 secondes, remplacait traqueur.exe et le relancait. Mesure sur le vrai exe
(faux site) : le fichier etait bien remplace, mais le nouveau programme heritait des variables _PYI_* de l'ancien, cherchait son
dossier de decompression deja efface et refusait de demarrer. Avec un accent dans le nom de session Windows, le .bat ne trouvait
meme pas les fichiers. Ici, plus de .bat (et installateur/prefixe_exe.py repare aussi le passage depuis une version <= 37) :

1. {site}/traqueur_maj.json donne la version, la taille et l'empreinte SHA-256 ; rien n'est remplace si elles ne concordent pas.
2. Windows laisse RENOMMER un programme ouvert : traqueur.exe -> traqueur_ancien.exe, puis le nouveau prend sa place.
3. Le nouveau est lance avec un environnement propre (acm_robustesse.relancer). S'il s'arrete aussitot en erreur, l'ancien
   est remis en place et continue ; la version fautive n'est pas reessayee avant 24 h (jamais de boucle).
4. traqueur_ancien.exe est efface au lancement suivant.
"""
import hashlib
import json
import os
import re
import time

import acm_robustesse

FICHIER_SITE = "traqueur_maj.json"
NOM_NOUVEAU = "traqueur_maj.part"
NOM_ANCIEN = "traqueur_ancien.exe"
NOM_ECHEC = "traqueur_maj_echec.json"
ATTENTE_APRES_ECHEC_S = 24 * 3600
SURVEILLANCE_DEPART_S = 5.0
TAILLE_MIN, TAILLE_MAX = 1_000_000, 200_000_000


def lire_annonce(texte):
    """Verifie traqueur_maj.json ; None si quoi que ce soit est douteux (on garde alors la version actuelle)."""
    try:
        d = json.loads(texte)
        v, t, h, f = int(d["version"]), int(d["taille"]), str(d["sha256"]).lower(), str(d["fichier"])
    except Exception:
        return None
    if v < 1 or not TAILLE_MIN <= t <= TAILLE_MAX or not re.fullmatch(r"[0-9a-f]{64}", h):
        return None
    if not re.fullmatch(r"dist/[A-Za-z0-9_.-]+\.exe", f) or ".." in f:
        return None
    return {"version": v, "taille": t, "sha256": h, "fichier": f}


def echec_recent(dossier, version, maintenant=None):
    maintenant = time.time() if maintenant is None else maintenant
    try:
        with open(os.path.join(dossier, NOM_ECHEC), encoding="utf-8") as f:
            d = json.load(f)
        return int(d["version"]) == version and 0 <= maintenant - float(d["quand"]) < ATTENTE_APRES_ECHEC_S
    except Exception:
        return False


def noter_echec(dossier, version, raison, maintenant=None):
    try:
        with open(os.path.join(dossier, NOM_ECHEC), "w", encoding="utf-8") as f:
            json.dump({"version": version, "quand": time.time() if maintenant is None else maintenant, "raison": str(raison)}, f)
    except Exception:
        pass


def _effacer(chemin):
    try:
        os.remove(chemin)
    except OSError:
        pass


def menage(dossier):
    """Au lancement : efface l'ancienne version et un telechargement interrompu (sans bruit s'ils sont encore ouverts)."""
    for nom in (NOM_ANCIEN, NOM_NOUVEAU, "traqueur_maj.exe", "_maj.bat"):
        _effacer(os.path.join(dossier, nom))


def telecharger(session_get, url, chemin, annonce, progres=None):
    h, n = hashlib.sha256(), 0
    r = session_get(url, timeout=60, stream=True)
    r.raise_for_status()
    with open(chemin, "wb") as f:
        for bloc in r.iter_content(chunk_size=262144):
            f.write(bloc)
            h.update(bloc)
            n += len(bloc)
            if n > annonce["taille"]:
                raise ValueError("fichier plus gros que prévu")
            if progres:
                progres(n, annonce["taille"])
        f.flush()
        os.fsync(f.fileno())
    if n != annonce["taille"] or h.hexdigest() != annonce["sha256"]:
        raise ValueError("fichier reçu incomplet ou abîmé")
    with open(chemin, "rb") as f:
        if f.read(2) != b"MZ":
            raise ValueError("ce n'est pas un programme")


def _essayer(action, essais=20, pause=0.25):
    """Un antivirus peut tenir le fichier une seconde ou deux : on insiste un peu avant d'abandonner."""
    for i in range(essais):
        try:
            return action()
        except OSError:
            if i == essais - 1:
                raise
            time.sleep(pause)


def remplacer(exe, nouveau):
    """Met le nouveau programme a la place de celui qui tourne. En cas d'echec, l'ancien retrouve sa place."""
    ancien = os.path.join(os.path.dirname(exe), NOM_ANCIEN)
    if os.path.exists(ancien):
        try:
            os.remove(ancien)
        except OSError:
            ancien = os.path.join(os.path.dirname(exe), "traqueur_ancien_%d.exe" % int(time.time()))
    _essayer(lambda: os.rename(exe, ancien))
    try:
        _essayer(lambda: os.rename(nouveau, exe))
    except OSError:
        _essayer(lambda: os.rename(ancien, exe))
        raise
    return ancien


def retablir(exe, ancien):
    rate = exe + ".rate"
    _effacer(rate)
    _essayer(lambda: os.rename(exe, rate))
    _essayer(lambda: os.rename(ancien, exe))
    _effacer(rate)


def mettre_a_jour(base_url, version_actuelle, exe, get, journal=print, relancer=None, attente=SURVEILLANCE_DEPART_S,
                  maintenant=None, progres=None):
    """True : la nouvelle version est lancee, l'appelant doit se fermer. False : on continue avec la version actuelle."""
    dossier = os.path.dirname(os.path.abspath(exe))
    menage(dossier)
    try:
        r = get(f"{base_url}/{FICHIER_SITE}", timeout=8)
        annonce = lire_annonce(r.text) if r.status_code == 200 else None
    except Exception:
        return False                     # pas d'Internet ou site indisponible
    if not annonce or annonce["version"] <= version_actuelle or echec_recent(dossier, annonce["version"], maintenant):
        return False
    journal(f"\n⬆️ Nouvelle version du traqueur ({annonce['version']}) : installation automatique, une minute au plus...")
    nouveau = os.path.join(dossier, NOM_NOUVEAU)
    try:
        telecharger(get, f"{base_url}/{annonce['fichier']}?v={annonce['version']}", nouveau, annonce, progres)
    except Exception as e:
        _effacer(nouveau)
        journal(f"⚠️ Téléchargement de la mise à jour impossible ({e}). Le traqueur continue ; nouvel essai au prochain lancement.")
        return False
    try:
        ancien = remplacer(exe, nouveau)
    except Exception as e:
        _effacer(nouveau)
        journal(f"⚠️ Mise à jour impossible : Windows refuse de remplacer traqueur.exe ({e}). Le traqueur continue avec la version actuelle.")
        return False
    try:
        p = (relancer or (lambda x: acm_robustesse.relancer(x, meipass=acm_robustesse.dossier_decompression())))(exe)
        fin = time.monotonic() + attente
        while time.monotonic() < fin:
            code = p.poll()
            if code is not None:
                raise RuntimeError(f"arrêt immédiat, code {code}")
            time.sleep(0.1)
    except Exception as e:
        noter_echec(dossier, annonce["version"], e, maintenant)
        try:
            retablir(exe, ancien)
        except OSError as e2:
            journal(f"⚠️ Ancienne version gardée sous le nom {os.path.basename(ancien)} ({e2}).")
        journal(f"⚠️ La nouvelle version n'a pas démarré ({e}). Le traqueur continue avec la version actuelle.")
        return False
    journal("✅ Mise à jour installée : le nouveau traqueur s'ouvre dans une autre fenêtre. Celle-ci se ferme.")
    return True
