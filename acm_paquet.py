# -*- coding: utf-8 -*-
"""v35 (22/12/2026) : gros paquet (personnages et vehicules) recu en plusieurs parties de moins de 1 Go.
L'hebergeur refuse (HTTP 413) tout fichier de plus de 1 Go : le site annonce les parties (nom, taille, empreinte) dans
api_efb package_info. Chaque partie est controlee puis GARDEE dans telechargements_paquets : une coupure ne fait refaire que la partie
en cours. Les fichiers identiques ne voyagent qu'une fois (acm_copies.json : [[source, [cibles]]]). Rien n'est remplace
dans le simulateur ici : ce module rend seulement un dossier complet et controle."""
import hashlib
import json
import os
import re
import shutil
import zipfile

MO = 1 << 20
COPIES = "acm_copies.json"


class SimulateurOuvert(Exception):
    pass


def parties_valides(info, version):
    """Liste des parties annoncees, ou [] (site sans parties : ancien telechargement en un seul fichier)."""
    p = (info or {}).get("parties")
    if not isinstance(p, dict) or p.get("version") != version or not isinstance(p.get("parties"), list) or not p["parties"]:
        return []
    for x in p["parties"]:
        if not re.match(r"^[0-9a-f]{64}$", str(x.get("sha256") or "")) or int(x.get("taille") or 0) <= 0:
            return []
    return p["parties"]


def sha256_fichier(f):
    h = hashlib.sha256()
    with open(f, "rb") as x:
        for b in iter(lambda: x.read(MO), b""):
            h.update(b)
    return h.hexdigest()


def taille_dossier(d):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs)


def verifier_place(dossier, octets, quoi):
    libre = shutil.disk_usage(dossier).free
    if libre < octets:
        raise OSError("place insuffisante %s : il faut %.1f Go libres, il en reste %.1f" % (quoi, octets / 1e9, libre / 1e9))


def telecharger(requests, url, params, parties, dossier, ouvert=lambda: False, dire=print):
    """Telecharge et controle chaque partie. Rend la liste des zips. Leve SimulateurOuvert si le simulateur demarre."""
    os.makedirs(dossier, exist_ok=True)
    zips = [os.path.join(dossier, "partie-%d-%s.zip" % (n, p["sha256"][:16])) for n, p in enumerate(parties, 1)]
    for f in os.listdir(dossier):   # parties d'une ancienne version (dossier a nous, noms a nous seulement)
        if re.match(r"^partie-\d+-[0-9a-f]{16}\.zip(\.part)?$", f) and os.path.join(dossier, f) not in zips:
            os.remove(os.path.join(dossier, f))
    total = sum(int(p["taille"]) for p in parties)
    avant, palier = 0, 0
    for n, (p, final) in enumerate(zip(parties, zips), 1):
        taille = int(p["taille"])
        if not (os.path.isfile(final) and os.path.getsize(final) == taille and sha256_fichier(final) == p["sha256"]):
            derniere = None
            for _essai in range(3):
                if ouvert():
                    raise SimulateurOuvert()
                try:
                    recu = 0
                    with requests.get(url, params=dict(params, partie=n), timeout=(20, 120), stream=True) as r:
                        r.raise_for_status()
                        with open(final + ".part", "wb") as f:
                            for bloc in r.iter_content(chunk_size=MO):
                                f.write(bloc)
                                recu += len(bloc)
                                if recu > taille:
                                    break
                                if (avant + recu) * 10 // total > palier:
                                    palier = (avant + recu) * 10 // total
                                    dire(f"   ... {palier * 10} %")
                                    if ouvert():
                                        raise SimulateurOuvert()
                    if recu != taille or sha256_fichier(final + ".part") != p["sha256"]:
                        raise OSError("partie %d/%d incomplete ou abimee" % (n, len(parties)))
                    os.replace(final + ".part", final)
                    derniere = None
                    break
                except SimulateurOuvert:
                    raise
                except Exception as e:
                    derniere = e
            if derniere is not None:
                raise derniere
        avant += taille
    return zips


def assembler(zips, dossier, paquet, info):
    """Extrait toutes les parties dans dossier, refait les copies, controle le nombre de fichiers et d'octets."""
    prefixe = paquet + "/"

    def sur(n):
        return isinstance(n, str) and n.startswith(prefixe) and ".." not in n and "\\" not in n and ":" not in n

    copies = []
    for f in zips:
        with zipfile.ZipFile(f) as z:
            noms = z.namelist()
            if COPIES in noms:
                copies += json.loads(z.read(COPIES).decode("utf-8"))
            z.extractall(dossier, members=[n for n in noms if sur(n)])
    for source, cibles in copies:
        for c in cibles:
            if not sur(source) or not sur(c):
                raise ValueError("copie refusee : " + str(c))
            d = os.path.join(dossier, *c.split("/"))
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copyfile(os.path.join(dossier, *source.split("/")), d)
    racine = os.path.join(dossier, paquet)
    nb = octets = 0
    for r, _, fs in os.walk(racine):
        for f in fs:
            nb += 1
            octets += os.path.getsize(os.path.join(r, f))
    if nb != int(info["fichiers"]) or octets != int(info["octets"]) or not os.path.isfile(os.path.join(racine, "manifest.json")):
        raise OSError("paquet incomplet : %d fichiers sur %s" % (nb, info["fichiers"]))
    return racine
