import time
import json
import math
import sys
import os
import re

# --- PROTECTION DES IMPORTATIONS ---
try:
    import requests
except ImportError:
    print("\n❌ ERREUR CRITIQUE : Le module 'requests' est manquant !")
    print("👉 Tapez dans votre terminal : pip install requests\n")
    input("Appuyez sur Entrée pour fermer...")
    sys.exit()

# Quand l'exe est compile (PyInstaller onefile), les DLL sont extraites dans un dossier
# temporaire (_MEIPASS). Sur certains systemes, Windows ne cherche pas les dependances
# d'un DLL charge par ctypes dans ce dossier par defaut : on l'ajoute explicitement.
if getattr(sys, 'frozen', False) and hasattr(os, 'add_dll_directory'):
    try:
        os.add_dll_directory(sys._MEIPASS)
    except Exception:
        pass

# Console redirigee (journal, tests) : un emoji impossible a encoder ne doit jamais arreter le traqueur
for _flux in (sys.stdout, sys.stderr):
    try:
        _flux.reconfigure(errors='replace')
    except Exception:
        pass

# v25 : extraction hors de TEMP (--runtime-tmpdir), certificats hors de TEMP, auto-reparation (acm_robustesse.py)
import acm_robustesse

if '--diag-runtime' in sys.argv[1:]:
    # Tests GitHub Actions : ou l'exe s'est decompresse, et quel fichier de certificats est utilise, puis sortie
    _diag = acm_robustesse.rapport_runtime()
    try:
        _diag['certificats'], _diag['origine_certificats'] = acm_robustesse.preparer_certificats()
    except Exception as _e:
        _diag['certificats'], _diag['origine_certificats'] = None, f'erreur : {_e}'
    print(json.dumps(_diag))
    sys.exit(0)

# Certificats de securite dans %LOCALAPPDATA%\AeroClubManager\certificats (copie stable de cacert.pem, sinon magasin Windows) :
# un nettoyage de TEMP ne coupe plus la connexion au site. La verification des certificats reste toujours active.
CERTIFICATS = acm_robustesse.Certificats(journal=print)
try:
    CERTIFICATS.preparer()
except Exception as _e:
    print(f"⚠️ Certificats de sécurité : {_e}")

import acm_installation
import acm_paquet   # v35 : gros paquet en plusieurs parties
import acm_maj      # v38 : mise a jour automatique solide

# Desinstallation (lancee par le desinstalleur) : nettoie les paquets ACM et le exe.xml puis quitte, avant tout le reste
acm_installation.executer_desinstallation_si_demandee()

BASE_URL = "https://aeroclubmanager.fr/msfs"
# Tests automatiques uniquement (GitHub Actions) : faux site local sur 127.0.0.1, jamais une autre adresse
if re.match(r"^http://127\.0\.0\.1:\d+$", os.environ.get("ACM_TRAQUEUR_URL_TEST", "")):
    BASE_URL = os.environ["ACM_TRAQUEUR_URL_TEST"]
VERSION_ACTUELLE = 41
DOSSIER_TRAQUEUR = os.path.dirname(os.path.abspath(sys.argv[0]))
CONFIG_PATH = os.path.join(DOSSIER_TRAQUEUR, 'config.json')
PAGE_INSTALLATION = "https://aeroclubmanager.fr/msfs/installer.php"

# v23 : commandes de tir (mission frappe air-sol) : touches du clavier et boutons de manette attribues dans la fenetre
# « Commandes de tir AeroClubManager » (AcmCommandes.exe, paquet des services au sol) ou sur la page du site ; AcmPilotage les lit.
ADRESSE_COMMANDES = "https://aeroclubmanager.fr/msfs/commandes_tir.php"
NOM_RACCOURCI_COMMANDES = "Commandes AeroClubManager.lnk"


def _lancer_detache(args, dossier):
    import subprocess
    subprocess.Popen(args, cwd=dossier, creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _ouvrir_page(adresse):
    import webbrowser
    webbrowser.open(adresse)


def ouvrir_commandes(dossier_sol=None, lancer=None, ouvrir_page=None):
    """v23 : ouvre la fenetre des commandes de tir (AcmCommandes.exe, avec le config.json du traqueur), sinon la page du site.
    Renvoie « fenetre » ou « page »."""
    dossier_sol = dossier_sol or os.path.join(DOSSIER_TRAQUEUR, 'services_sol')
    exe = os.path.join(dossier_sol, 'AcmCommandes.exe')
    if os.path.isfile(exe):
        (lancer or _lancer_detache)([exe, '--config', CONFIG_PATH], dossier_sol)
        return 'fenetre'
    (ouvrir_page or _ouvrir_page)(ADRESSE_COMMANDES)
    return 'page'


def creer_raccourci_commandes(cfg, exe_traqueur, dossier_sol, executer=None):
    """v23 : raccourci « Commandes AeroClubManager » sur le bureau (traqueur.exe --commandes), cree UNE fois : s'il est supprime,
    il n'est pas recree (cfg['raccourci_commandes']). Bureau reel (OneDrive compris) donne par Windows. True si cfg a change."""
    if cfg.get('raccourci_commandes') or not os.path.isfile(os.path.join(dossier_sol, 'AcmCommandes.exe')):
        return False
    q = lambda s: "'" + str(s).replace("'", "''") + "'"   # chaine PowerShell entre apostrophes
    script = ("$d = [Environment]::GetFolderPath('Desktop'); "
              "$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d " + q(NOM_RACCOURCI_COMMANDES) + ")); "
              "$s.TargetPath = " + q(exe_traqueur) + "; $s.Arguments = '--commandes'; "
              "$s.WorkingDirectory = " + q(os.path.dirname(exe_traqueur)) + "; "
              "$s.IconLocation = " + q(os.path.join(dossier_sol, 'AcmCommandes.exe') + ",0") + "; "
              "$s.Description = 'Commandes de tir AeroClubManager : touches et boutons de manette'; $s.Save()")
    if executer is None:
        import subprocess

        def executer(cmd):
            return subprocess.run(cmd, capture_output=True, timeout=30, creationflags=0x08000000).returncode == 0
    try:
        ok = executer(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script])
    except Exception:
        ok = False
    if ok:
        cfg['raccourci_commandes'] = True
    return bool(ok)


def touche_console_commandes(kbhit=None, getwch=None, ouvrir=None):
    """v23 : touche C dans la fenetre du traqueur -> commandes de tir. Ne bloque jamais (touches deja tapees seulement)."""
    try:
        if kbhit is None:
            import msvcrt
            kbhit, getwch = msvcrt.kbhit, msvcrt.getwch
        demande = False
        for _i in range(32):
            if not kbhit():
                break
            ch = getwch()
            if ch in ('\x00', '\xe0'):
                getwch()          # touche speciale (fleches, F1...) : 2 codes
            elif ch in ('c', 'C'):
                demande = True
        if demande:
            quoi = (ouvrir or ouvrir_commandes)()
            try:
                print("🎮 Ouverture des commandes de tir (" + str(quoi) + ")...")
            except Exception:
                pass   # console qui n'affiche pas les emojis : la fenetre est ouverte quand meme
            return True
    except Exception:
        pass
    return False


# v23 : raccourci « Commandes AeroClubManager » (traqueur.exe --commandes) : fenetre des commandes, sans lancer un 2e traqueur
if '--commandes' in sys.argv[1:]:
    try:
        ouvrir_commandes()
    except Exception as _e:
        print(f"⚠️ Commandes de tir : {_e}")
    sys.exit()


# v40 : lance par le simulateur, le traqueur s'ouvre dans sa propre fenetre, hors du simulateur, sinon Windows (Store) et Steam
# croient le jeu encore ouvert et refusent de le relancer (acm_sortie.py). Avant le verrou : c'est le nouveau traqueur qui le prend.
import acm_sortie

DANS_LE_SIMULATEUR = False


def sortir_du_simulateur():
    global DANS_LE_SIMULATEUR
    if not getattr(sys, 'frozen', False):
        return
    import acm_veilleur as _v
    bilan = acm_sortie.sortir(os.path.abspath(sys.executable), lambda: _v.verrou_existe(_v.MUTEX_TRAQUEUR),
                              relance=acm_robustesse.est_relance(sys.argv))
    if bilan == "sorti":
        sys.exit(0)
    DANS_LE_SIMULATEUR = bilan == "reste"
    if DANS_LE_SIMULATEUR:
        print("ℹ️ Après votre vol, fermez cette fenêtre avant de relancer le simulateur, sinon il se croira encore ouvert.")


try:
    sortir_du_simulateur()
except Exception as _e:
    print(f"⚠️ Ouverture séparée du simulateur : {_e}")


def une_seule_instance():
    """Empeche deux traqueurs de tourner en meme temps (ex: lance a la main PUIS par MSFS),
    ce qui enverrait chaque atterrissage deux fois au serveur."""
    if os.name != 'nt':
        return
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    # v25 : traqueur relance automatiquement (fichiers temporaires effaces) : l'ancien libere le verrou en quelques secondes
    attente = 20.0 if acm_robustesse.est_relance(sys.argv) else 0.0
    if not acm_robustesse.attendre_verrou(lambda: k32.CreateMutexW(None, False, "AeroClubManagerTraqueur"),
                                         k32.CloseHandle, ctypes.get_last_error, attente):
        print("ℹ️ Le traqueur est deja ouvert dans une autre fenetre. Fermeture de celle-ci.")
        time.sleep(3)
        sys.exit()


une_seule_instance()


def verifier_mise_a_jour():
    """v38 : mise a jour automatique (acm_maj.py). Ne fait rien en mode developpement (script .py, pas l'exe compile)."""
    if not getattr(sys, 'frozen', False):
        return
    if acm_maj.mettre_a_jour(BASE_URL, VERSION_ACTUELLE, os.path.abspath(sys.executable), requests.get, journal=print):
        sys.exit()


# apres le verrou : jamais deux traqueurs en train de remplacer le meme fichier
verifier_mise_a_jour()


def _avant_relance():
    """v25 : avant un redemarrage automatique, AcmPilotage est arrete proprement (le nouveau traqueur le relance)."""
    try:
        if globals().get('pilotage') is not None:
            pilotage.arreter()
    except Exception:
        pass
    try:
        if globals().get('effets_mission') is not None:
            effets_mission.fermer()
    except Exception:
        pass


# v25 : fichiers indispensables effaces pendant que le traqueur tourne -> message en francais et redemarrage (une fois)
SURVEILLANCE = acm_robustesse.Surveillance(journal=lambda t: journal(t), avant_relance=_avant_relance, certificats=CERTIFICATS)
if getattr(sys, 'frozen', False):
    try:
        acm_robustesse.nettoyer_runtime(garder=getattr(sys, '_MEIPASS', None))   # restes d'anciens lancements
    except Exception:
        pass
    if acm_robustesse.est_relance(sys.argv):
        print("✅ Traqueur redémarré avec des fichiers neufs.")


def charger_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
                if isinstance(cfg, dict):
                    return cfg
        except Exception:
            pass
    return {}


def sauver_config(cfg):
    # v23 : la fenetre des commandes de tir (AcmCommandes.exe) ecrit aussi « commandes_tir » dans ce fichier pendant que le
    # traqueur tourne : la version la plus recente (champ « maj ») est gardee, jamais ecrasee par la copie en memoire
    try:
        disque = charger_config().get('commandes_tir')
        actuel = cfg.get('commandes_tir')
        if isinstance(disque, dict) and (not isinstance(actuel, dict) or int(disque.get('maj', 0) or 0) > int(actuel.get('maj', 0) or 0)):
            cfg['commandes_tir'] = disque
    except Exception:
        pass
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)


def charger_token():
    """Cle du pilote : config.json, sinon code de liaison laisse par l'installateur, sinon fenetre de secours
    ou il recopie le code a 6 caracteres affiche sur le site (une ancienne cle API complete est aussi acceptee)."""
    cfg = charger_config()
    if cfg.get('api_token') and not acm_installation.lire_fichier_appairage(DOSSIER_TRAQUEUR):
        return cfg['api_token']
    print("=" * 60)
    print("🔑 Liaison du traqueur AeroClubManager avec votre compte...")
    print("=" * 60)
    token = acm_installation.obtenir_cle(requests, BASE_URL, DOSSIER_TRAQUEUR, VERSION_ACTUELLE,
                                         charger_config, sauver_config, adresse_page=PAGE_INSTALLATION)
    if not token:
        print("\nℹ️ Le traqueur n'est pas encore relié à votre compte.")
        print(f"   Ouvrez {PAGE_INSTALLATION} : votre code de liaison y est affiché, puis relancez le traqueur.")
        try:
            input("Appuyez sur Entrée pour fermer...")
        except Exception:
            pass
        sys.exit()
    return token


API_TOKEN = charger_token()


def verifier_token(token):
    """True si le site accepte la cle, False si elle est refusee, None si le site est injoignable."""
    try:
        r = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package_info", "api_token": token}, timeout=10)
        return r.status_code != 401
    except Exception:
        return None


if verifier_token(API_TOKEN) is False:
    print("\n❌ Ta clé API n'est plus valide (compte recréé ou clé régénérée sur le site).")
    _cfg = charger_config()
    _cfg.pop('api_token', None)
    sauver_config(_cfg)
    API_TOKEN = charger_token()

# Premier contact : la page « Installer AeroClubManager » du site passe au vert
MSFS_TROUVES = acm_installation.detecter_msfs(journal=lambda t: acm_installation.ecrire_journal(DOSSIER_TRAQUEUR, t), essais=3, pause=3.0)
acm_installation.envoyer_contact(requests, BASE_URL, API_TOKEN, VERSION_ACTUELLE, "demarrage",
                                 [n for n, _d in MSFS_TROUVES], False)


# =========================================================
# LANCEMENT AUTOMATIQUE AVEC MSFS (fichier exe.xml du simulateur)
# =========================================================
NOM_ADDON_EXE_XML = "AeroClubManager Traqueur"
EMPLACEMENTS_MSFS_CONNUS = [
    r"%LOCALAPPDATA%\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalCache",         # MSFS 2024 Microsoft Store / Xbox
    r"%APPDATA%\Microsoft Flight Simulator 2024",                                    # MSFS 2024 Steam
    r"%LOCALAPPDATA%\Packages\Microsoft.FlightSimulator_8wekyb3d8bbwe\LocalCache",   # MSFS 2020 Microsoft Store / Xbox
    r"%APPDATA%\Microsoft Flight Simulator",                                         # MSFS 2020 Steam
]


def detecter_dossiers_msfs():
    """Dossiers de configuration MSFS presents sur ce PC (UserCfg.opt lisible). v19 : sonde robuste (jonction vers un autre
    disque, dossier chiffre), puis X:\\WpSystem\\<SID>\\... sur tous les disques locaux ; diagnostic exact dans le journal."""
    return [d for _n, d in acm_installation.detecter_msfs(journal=journal)]


def journal(texte):
    """Message visible : console ET fichier traqueur_journal.txt (v18)."""
    print(texte)
    acm_installation.ecrire_journal(DOSSIER_TRAQUEUR, texte)


def dossiers_msfs(cfg=None):
    """Dossiers de configuration MSFS valables (v18) : ceux du config.json s'ils contiennent UserCfg.opt et ne sont pas
    sous WindowsApps, sinon ceux trouves automatiquement ; config.json est corrige s'il le faut. Utilise partout
    (exe.xml, tablette, effets, personnages, avions, services au sol)."""
    cfg = charger_config() if cfg is None else cfg
    dossiers, change = acm_installation.dossiers_msfs_valides(cfg, detecter=detecter_dossiers_msfs, journal=journal)
    if change:
        try:
            frais = charger_config()
            if dossiers:
                frais['dossiers_msfs'] = dossiers
                frais.pop('lancement_auto_ignore', None)   # v19 : vieux reglage v17/v18 retire des que MSFS est trouve
                frais.pop('fenetre_msfs_annulee', None)
            else:
                frais.pop('dossiers_msfs', None)
            sauver_config(frais)
            journal(f"📁 Dossiers MSFS corrigés dans config.json : {', '.join(dossiers) if dossiers else 'aucun pour l’instant'}.")
        except Exception:
            pass
    return dossiers


def demander_dossier_msfs(choisir=None, essais_max=3):
    """Aucune installation trouvee automatiquement : le pilote designe lui-meme le dossier de CONFIGURATION (v18 : refus
    d'un dossier sans UserCfg.opt ou sous WindowsApps, avec explication et nouvel essai)."""
    explication = ("Le traqueur AeroClubManager n'a pas trouvé tout seul le dossier de configuration de votre simulateur.\n\n"
                   "C'est le dossier qui contient le fichier UserCfg.opt :\n"
                   "  • Microsoft Store / Xbox : %LOCALAPPDATA%\\Packages\\Microsoft.Limitless_8wekyb3d8bbwe\\LocalCache\n"
                   "    (jeu installé sur un autre disque : X:\\WpSystem\\...\\Microsoft.Limitless_8wekyb3d8bbwe\\LocalCache)\n"
                   "  • Steam : %APPDATA%\\Microsoft Flight Simulator 2024\n\n"
                   "Ce n'est PAS le dossier d'installation du jeu (WindowsApps).\n\n"
                   "Sans ce dossier, le traqueur ne pourra pas se lancer avec le simulateur ni installer la tablette. "
                   "Si vous annulez, il cherchera de nouveau automatiquement à son prochain démarrage.\n\n"
                   "Voulez-vous choisir ce dossier maintenant ?")
    print("\n📁 Le traqueur n'a pas trouvé MSFS automatiquement (détails dans traqueur_journal.txt).")
    print("   " + explication.replace("\n", "\n   "))

    def fenetre():
        import tkinter
        from tkinter import filedialog, messagebox
        racine = tkinter.Tk()
        racine.withdraw()
        racine.attributes('-topmost', True)
        try:
            racine.iconbitmap(os.path.join(DOSSIER_TRAQUEUR, "acm.ico"))
        except Exception:
            pass
        d = None
        if messagebox.askokcancel("AeroClubManager — dossier du simulateur", explication, parent=racine):
            depart = os.path.expandvars(r"%LOCALAPPDATA%\Packages")
            d = filedialog.askdirectory(parent=racine, title="Dossier de configuration de MSFS (celui qui contient UserCfg.opt)",
                                        initialdir=depart if acm_installation.dossier_existe(depart) else None)
        racine.destroy()
        return d

    choisir = choisir or fenetre
    for _essai in range(essais_max):
        try:
            dossier = choisir()
        except Exception as e:
            journal(f"⚠️ Impossible d'ouvrir la fenêtre de sélection ({e}).")
            return None
        if not dossier:
            return None
        dossier = os.path.normpath(dossier)
        retenu, raison = acm_installation.dossier_msfs_retenu(dossier)
        if not raison:
            return retenu
        journal(f"⚠️ Dossier refusé : {dossier} ({raison}). Choisissez le dossier qui contient UserCfg.opt.")
    return None


def inscrire_dans_exe_xml(dossier, chemin_exe):
    """Ajoute (ou met a jour) le traqueur dans le exe.xml de MSFS, sans toucher aux autres add-ons."""
    import xml.etree.ElementTree as ET
    import shutil

    exe_xml = os.path.join(dossier, "exe.xml")
    existe = acm_installation.fichier_existe(exe_xml)   # v19 : jamais os.path.isfile seul (dossier en jonction / chiffre)
    if existe:
        arbre = ET.parse(exe_xml)
        racine = arbre.getroot()
    else:
        racine = ET.Element("SimBase.Document", {"Type": "SimConnect", "version": "1,0"})
        ET.SubElement(racine, "Descr").text = "SimConnect"
        ET.SubElement(racine, "Filename").text = "SimConnect.xml"
        ET.SubElement(racine, "Disabled").text = "False"
        arbre = ET.ElementTree(racine)

    for addon in racine.findall("Launch.Addon"):
        if (addon.findtext("Name") or "") == NOM_ADDON_EXE_XML:
            chemin_actuel = addon.find("Path")
            if chemin_actuel is not None and chemin_actuel.text == chemin_exe:
                return False  # deja inscrit avec le bon chemin, rien a faire
            if chemin_actuel is None:
                chemin_actuel = ET.SubElement(addon, "Path")
            chemin_actuel.text = chemin_exe
            break
    else:
        addon = ET.SubElement(racine, "Launch.Addon")
        ET.SubElement(addon, "Name").text = NOM_ADDON_EXE_XML
        ET.SubElement(addon, "Disabled").text = "False"
        ET.SubElement(addon, "Path").text = chemin_exe

    if existe:
        shutil.copy2(exe_xml, exe_xml + ".bak_aeroclub")
    if hasattr(ET, "indent"):
        ET.indent(arbre, space="    ")
    arbre.write(exe_xml, encoding="utf-8", xml_declaration=True)
    return True


def configurer_lancement_auto():
    if not getattr(sys, 'frozen', False):
        return  # uniquement pour l'exe compile (le chemin d'un .py lance par python n'a pas de sens ici)
    cfg = charger_config()
    # v19 : « lancement_auto_ignore » (ecrit par v17/v18 des que la fenetre etait annulee ou la detection ratee) ne bloque
    # plus rien : la detection est refaite a chaque demarrage et dossiers_msfs() retire ce vieux reglage des qu'elle reussit.
    dossiers = dossiers_msfs(cfg)
    if not dossiers:
        import datetime
        aujourd_hui = datetime.date.today().isoformat()
        if charger_config().get('fenetre_msfs_annulee') == aujourd_hui:
            journal("⚠️ Dossier de MSFS toujours introuvable : lancement automatique non configuré pour l'instant "
                    "(nouvel essai au prochain démarrage du traqueur).")
            return
        choix = demander_dossier_msfs()
        cfg = charger_config()
        if not choix:
            # fenetre fermee : on ne la remontre pas avant demain, mais la detection automatique continue a chaque demarrage
            cfg['fenetre_msfs_annulee'] = aujourd_hui
            sauver_config(cfg)
            journal("ℹ️ Dossier de MSFS non choisi : le traqueur le cherchera de nouveau automatiquement à son prochain démarrage.")
            return
        dossiers = [choix]
        cfg['dossiers_msfs'] = dossiers
        cfg.pop('lancement_auto_ignore', None)
        cfg.pop('fenetre_msfs_annulee', None)
        sauver_config(cfg)

    chemin_exe = os.path.abspath(sys.argv[0])
    # v18 : un echec d'ecriture du exe.xml est note dans le journal et les autres dossiers trouves sont essayes
    a_essayer = list(dossiers) + [d for d in detecter_dossiers_msfs() if all(not acm_installation.meme_dossier(d, x) for x in dossiers)]
    reussis = 0
    for dossier in a_essayer:
        try:
            if inscrire_dans_exe_xml(dossier, chemin_exe):
                journal(f"✅ Le traqueur se lancera automatiquement avec MSFS ({dossier}).")
            reussis += 1
        except Exception as e:
            journal(f"⚠️ Impossible d'écrire le lancement automatique dans {os.path.join(dossier, 'exe.xml')} ({e}).")
    if not reussis:
        journal("⚠️ Lancement automatique avec MSFS NON configuré : lancez le traqueur vous-même avant le simulateur "
                "(le veilleur AeroClubManager le lancera aussi s'il le voit absent).")


try:
    configurer_lancement_auto()
except Exception as e:
    print(f"⚠️ Lancement automatique non configure ({e}). Le traqueur fonctionne normalement.")


# =========================================================
# VEILLEUR (v18) : petit programme lance avec Windows qui demarre le traqueur s'il voit MSFS ouvert sans lui
# =========================================================
import acm_veilleur


def _empreinte(chemin):
    import hashlib
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def installer_veilleur():
    """Copie acm_veilleur.exe (embarque dans traqueur.exe) a cote du traqueur, l'inscrit au demarrage de Windows
    (HKCU, sans administrateur) et le lance s'il ne tourne pas. Desactivable : « veilleur_ignore »: true dans config.json."""
    if not getattr(sys, 'frozen', False):
        return
    if charger_config().get('veilleur_ignore'):
        return
    source = os.path.join(getattr(sys, '_MEIPASS', ''), acm_veilleur.NOM_EXE)
    if not os.path.isfile(source):
        return
    cible = os.path.join(DOSSIER_TRAQUEUR, acm_veilleur.NOM_EXE)
    if not os.path.isfile(cible) or _empreinte(source) != _empreinte(cible):
        if acm_veilleur.verrou_existe(acm_veilleur.MUTEX_VEILLEUR):
            acm_veilleur.arreter_veilleur()   # ancienne version en cours : remplacee
            time.sleep(1.5)
        import shutil
        shutil.copyfile(source, cible + ".tmp")
        os.replace(cible + ".tmp", cible)
        journal("🔔 Veilleur AeroClubManager installé : si vous ouvrez MSFS sans le traqueur, il le lancera pour vous.")
    if acm_veilleur.inscrire_demarrage_windows(cible):
        journal("🔔 Veilleur inscrit au démarrage de Windows.")
    if DANS_LE_SIMULATEUR:
        return   # v40 : ouvert d'ici, il ferait partie du simulateur et l'empecherait de se rouvrir ; Windows l'ouvrira a la prochaine session
    if not acm_veilleur.verrou_existe(acm_veilleur.MUTEX_VEILLEUR):
        import subprocess
        subprocess.Popen([cible], cwd=DOSSIER_TRAQUEUR, creationflags=0x00000008 | 0x08000000, close_fds=True,
                         env=acm_robustesse.environnement_propre(os.environ, acm_robustesse.dossier_decompression()))   # v38


try:
    installer_veilleur()
except Exception as e:
    journal(f"⚠️ Veilleur non installé ({e}). Le traqueur fonctionne normalement.")


# =========================================================
# APP DE LA TABLETTE EFB (MSFS 2024) : installation / mise a jour automatique dans Community
# =========================================================
NOM_PAQUET_EFB = "aeroclubmanager-efb"
DOSSIER_APP_EFB = ("html_ui", "efb_ui", "efb_apps", "AeroClubManager")


def dossier_community(dossier_msfs):
    """Dossier Community indique par InstalledPackagesPath dans le UserCfg.opt du simulateur."""
    try:
        with open(os.path.join(dossier_msfs, "UserCfg.opt"), "r", encoding="utf-8", errors="ignore") as f:
            for ligne in f:
                ligne = ligne.strip()
                if ligne.startswith("InstalledPackagesPath"):
                    chemin = ligne[len("InstalledPackagesPath"):].strip().strip('"')
                    # v19 : chemin officiel du UserCfg.opt, seulement pour les paquets ; s'il passe par une jonction que
                    # Python voit mal, on prend sa cible reelle
                    # v22 : aussi quand un dossier parent est une jonction que ce processus ne peut pas traverser
                    # (WinError 448 : traqueur lance par l'installateur) -> cible de la jonction, ou dossier MSFS connu
                    return acm_installation.chemin_utilisable(os.path.join(chemin, "Community"), dossiers_connus=[dossier_msfs])
    except Exception:
        pass
    return None


def regenerer_layout(racine):
    """MSFS ne voit que les fichiers listes dans layout.json : on le reecrit apres ajout du config.json."""
    contenu = []
    for dossier, _sous, fichiers in os.walk(racine):
        for nom in fichiers:
            if nom in ("layout.json", "manifest.json"):
                continue
            chemin = os.path.join(dossier, nom)
            st = os.stat(chemin)
            contenu.append({
                "path": os.path.relpath(chemin, racine).replace(os.sep, "/"),
                "size": st.st_size,
                "date": int((st.st_mtime + 11644473600) * 10**7),  # FILETIME Windows
            })
    contenu.sort(key=lambda e: e["path"])
    with open(os.path.join(racine, "layout.json"), "w", encoding="utf-8") as f:
        json.dump({"content": contenu}, f, indent=2)


_MSFS_VU = {"ouvert": False}   # v41 : derniere reponse sure


def msfs_ouvert():
    """v41 : instantane de Windows (quelques millisecondes) au lieu de tasklist, qui pouvait bloquer la boucle sans limite ;
    tasklist (10 s au plus) en secours. Windows ne repond pas : derniere reponse connue (jamais « ferme » en plein vol)."""
    try:
        import acm_panneaux
        _MSFS_VU["ouvert"] = bool(acm_panneaux.processus_en_cours().get("flightsimulator2024.exe"))
    except Exception:
        pass
    return _MSFS_VU["ouvert"]


# v21 : aucun paquet de Community (tablette, effets, personnages, avions) ni programme des services au sol n'est remplace
# pendant que le simulateur (ou le programme) tourne. La mise a jour est mise de cote et refaite des que le simulateur se
# ferme (traqueur toujours ouvert) ou au prochain demarrage du traqueur. (23/10 : tablette remplacee en plein vol, disparue.)
MAJ_EN_ATTENTE = {}   # nom -> fonction d'installation a relancer
_MAJ_REPORTEES = set()   # mises a jour remises en attente pendant l'essai en cours
# v22 : « infos » nom -> (quoi, version) pour des messages precis ; « annoncees » : « 🔧 ... » deja affiche ;
# « echecs » nom -> (nombre, prochain essai) : une erreur ne fait plus abandonner la mise a jour, elle est refaite plus tard
_MAJ_ESSAI = {"dernier": 0.0, "annonce": False, "infos": {}, "annoncees": set(), "echecs": {}}


def reporter_maj(nom, fonction, message, quoi=None, version=None, raison=None):
    """Met la mise a jour de cote (une seule fois le message, console + journal).
    v24 : « raison » (programme qui bloque, fichier verrouille...) reprise dans « impossible pour l'instant (...) »."""
    if nom not in MAJ_EN_ATTENTE:
        journal(message)
    MAJ_EN_ATTENTE[nom] = fonction
    if quoi:
        _MAJ_ESSAI["infos"][nom] = (quoi, version)
    if raison:
        _MAJ_ESSAI.setdefault("raisons", {})[nom] = raison
    _MAJ_REPORTEES.add(nom)


def reporter_si_msfs_ouvert(nom, fonction, message, quoi=None, version=None):
    """Vrai si le simulateur est ouvert : rien n'est touche, la mise a jour attend sa fermeture."""
    if not msfs_ouvert():
        return False
    reporter_maj(nom, fonction, message, quoi, version)
    return True


def message_attente(quoi, version):
    return (f"⏳ Une nouvelle version {quoi} ({version}) est prête : elle s'installera dès que vous fermerez le simulateur "
            f"(laissez le traqueur ouvert).")


def installer_maj_en_attente(intervalle=30):
    """Appelee souvent (boucle principale, attente du simulateur) ; au plus un essai toutes les « intervalle » secondes.
    Simulateur ferme : installe les mises a jour mises de cote, avant son prochain lancement. Renvoie le nombre tente.
    v22 : une mise a jour qui echoue (site injoignable, dossier Community illisible...) ou qui renvoie False reste en
    attente et est refaite (30 s, puis de plus en plus espace, 10 min au plus) : plus jamais abandonnee en silence."""
    if not MAJ_EN_ATTENTE or time.time() - _MAJ_ESSAI["dernier"] < intervalle:
        return 0
    _MAJ_ESSAI["dernier"] = time.time()
    if msfs_ouvert():
        _MAJ_ESSAI["annonce"] = False
        return 0
    faites = 0
    for nom, fonction in list(MAJ_EN_ATTENTE.items()):
        nb_echecs, prochain = _MAJ_ESSAI["echecs"].get(nom, (0, 0.0))
        if time.time() < prochain:
            continue
        quoi, version = _MAJ_ESSAI["infos"].get(nom, (None, None))
        etiquette = (f"{quoi} {version}" if version else quoi) if quoi else f"« {nom} »"
        if nom not in _MAJ_ESSAI["annoncees"]:
            _MAJ_ESSAI["annoncees"].add(nom)
            journal(f"🔧 Simulateur fermé : installation {etiquette}… (patientez avant de le relancer)")
        _MAJ_REPORTEES.discard(nom)
        raisons = _MAJ_ESSAI.setdefault("raisons", {})
        ancienne_raison = raisons.pop(nom, None)
        faites += 1
        try:
            resultat = fonction()
        except Exception as e:
            resultat, erreur = False, e
        else:
            erreur = None
        if resultat is False:
            nb_echecs += 1
            delai = min(600, 30 * 2 ** min(nb_echecs - 1, 5))
            _MAJ_ESSAI["echecs"][nom] = (nb_echecs, time.time() + delai)
            cause = erreur if erreur is not None else raisons.get(nom)   # v24 : jamais sans la raison quand elle est connue
            if erreur is not None or nb_echecs == 1 or (cause and cause != ancienne_raison):
                raison = f" ({cause})" if cause else ""
                journal(f"⚠️ Installation {etiquette} impossible pour l'instant{raison} : nouvel essai automatique dans "
                        f"{delai} s.")
            continue
        if nom in _MAJ_REPORTEES:   # remise en attente (simulateur rouvert pendant le telechargement...) : sans message
            # v24 : « 🔧 ... » de nouveau seulement si le simulateur a ete rouvert (plus de repetition toutes les 11 s)
            if msfs_ouvert():
                _MAJ_ESSAI["annoncees"].discard(nom)
            continue
        MAJ_EN_ATTENTE.pop(nom, None)
        _MAJ_ESSAI["infos"].pop(nom, None)
        _MAJ_ESSAI["echecs"].pop(nom, None)
        _MAJ_ESSAI["annoncees"].discard(nom)
        journal(f"✅ Installation {etiquette} terminée : prise en compte au prochain démarrage du simulateur.")
    return faites


def lancer_installation(nom, fonction, quoi):
    """v22 : installation au demarrage du traqueur. Si elle n'a pas pu se faire (False : site injoignable, dossier Community
    illisible... ; ou erreur), elle est mise en attente et refaite automatiquement, au lieu d'etre oubliee jusqu'au
    prochain demarrage."""
    try:
        resultat = fonction()
        erreur = None
    except Exception as e:
        resultat, erreur = False, e
    if resultat is False:
        cause = erreur if erreur is not None else _MAJ_ESSAI.get("raisons", {}).get(nom)   # v24 : raison connue affichee
        raison = f" ({cause})" if cause else ""
        reporter_maj(nom, fonction, f"⚠️ Installation {quoi} impossible pour l'instant{raison} : nouvel essai automatique "
                                    f"dans 30 s (le traqueur fonctionne normalement).", quoi)
        _MAJ_ESSAI["echecs"][nom] = (1, time.time() + 30)
    return resultat


def community_introuvable(dossiers):
    """v22 : False (a refaire) si le simulateur est trouve mais pas son dossier Community ; None si aucun simulateur."""
    if not dossiers:
        return None
    acm_installation.journal_une_fois(journal, "⚠️ Dossier Community du simulateur introuvable pour l'instant (dossiers : "
                                      + ", ".join(dossiers) + ") : la tablette et les paquets AeroClubManager seront "
                                      "installés dès qu'il sera lisible.")
    return False


def pids_simulateur():
    """PID des processus FlightSimulator2024.exe (vide si aucun)."""
    try:
        import subprocess
        sortie = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq FlightSimulator2024.exe"],
                                capture_output=True, text=True, creationflags=0x08000000, timeout=15).stdout   # v41
    except Exception:
        return []
    pids = []
    for ligne in sortie.splitlines():
        champs = [c.strip().strip('"') for c in ligne.split('","')]
        if len(champs) > 1 and champs[0].lower() == "flightsimulator2024.exe" and champs[1].isdigit():
            pids.append(int(champs[1]))
    return pids


def fenetre_simulateur_visible(pids=None):
    """Vrai si un processus du simulateur a une fenetre visible (en marche ou en chargement) ; faux s'il n'en a plus aucune
    (il est en train de se fermer : la fenetre disparait d'abord, le processus reste encore plusieurs secondes)."""
    pids = set(pids_simulateur() if pids is None else pids)
    if not pids:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        trouve = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def chaque(hwnd, _l):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids and user32.IsWindowVisible(hwnd):
                trouve.append(hwnd)
                return False
            return True
        user32.EnumWindows(chaque, 0)
        return bool(trouve)
    except Exception:
        return True   # dans le doute : simulateur considere comme ouvert (rien n'est remplace)


def attendre_fermeture_simulateur(delai=60, pas=2):
    """v22 : au demarrage, le simulateur peut etre EN TRAIN de se fermer (processus encore la, plus de fenetre) : on attend
    jusqu'a « delai » secondes qu'il disparaisse avant de decider d'installer ou de reporter les mises a jour. S'il a une
    fenetre (vraiment ouvert, ou en chargement), on n'attend pas. Renvoie True si le simulateur est ferme a la fin."""
    if not msfs_ouvert():
        return True
    if fenetre_simulateur_visible():
        return False
    print(f"⏳ Le simulateur est en train de se fermer : attente de sa fermeture complète ({delai} s au plus) "
          f"avant de vérifier les mises à jour...")
    debut = time.time()
    while time.time() - debut < delai:
        time.sleep(pas)
        if not msfs_ouvert():
            print("✅ Simulateur fermé : vérification des mises à jour.")
            return True
        if fenetre_simulateur_visible():
            return False   # il a ete relance : les mises a jour attendront sa fermeture
    return not msfs_ouvert()


DELAI_SIMCONNECT = 20.0   # v22 : reponse du simulateur attendue au plus 20 s par essai de connexion


def ouvrir_simconnect(classe, delai=20.0):
    """v22 : connexion SimConnect qui ne peut plus bloquer le traqueur. La bibliotheque attend la reponse du simulateur
    dans une boucle sans fin (« while self.ok is False ») : si le simulateur se ferme (ou se bloque) pendant la connexion,
    le traqueur restait fige, sans plus jamais installer les mises a jour en attente. Ici la connexion se fait dans un fil
    a part ; sans reponse apres « delai » secondes, elle est abandonnee proprement et une erreur est levee."""
    import threading
    sim = classe(auto_connect=False)
    erreurs = []

    def connexion():
        try:
            sim.connect()
        except Exception as e:
            erreurs.append(e)
    fil = threading.Thread(target=connexion, daemon=True)
    fil.start()
    fil.join(delai)
    if erreurs:
        raise erreurs[0]
    if fil.is_alive() or getattr(sim, "ok", False) is not True:
        sim.ok = None     # fait sortir la boucle d'attente de la bibliotheque
        sim.quit = 1      # arrete son fil de lecture
        fil.join(2)
        try:
            minuteur = getattr(sim, "timerThread", None)
            if minuteur is not None:
                minuteur.join(2)
            sim.dll.Close(sim.hSimConnect)
        except Exception:
            pass
        raise ConnectionError(f"le simulateur n'a pas répondu en {int(delai)} s (fermeture ou chargement en cours)")
    return sim


def installer_app_efb():
    if not getattr(sys, 'frozen', False):
        return
    import io
    import shutil
    import tempfile
    import zipfile

    cfg = charger_config()
    dossiers = dossiers_msfs(cfg)   # v18 : dossiers verifies (UserCfg.opt, jamais WindowsApps)
    communautes = [c for c in (dossier_community(d) for d in dossiers) if c]
    if not communautes:
        return community_introuvable(dossiers)   # v22 : simulateur trouve mais Community illisible -> a refaire
    # La cle de la tablette suit celle du traqueur (compte recree, cle regeneree) : corrigee a chaque demarrage
    cles_a_corriger = []
    for communaute in communautes:
        app = os.path.join(communaute, NOM_PAQUET_EFB, *DOSSIER_APP_EFB)
        if not os.path.isdir(app):
            continue
        try:
            with open(os.path.join(app, "config.json"), encoding="utf-8") as f:
                ancienne = (json.load(f).get("api_token") or "").strip()
        except Exception:
            ancienne = ""
        if ancienne != API_TOKEN:
            cles_a_corriger.append(communaute)
    try:
        version = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package_info", "api_token": API_TOKEN}, timeout=10).json().get("version")
    except Exception:
        version = None
        if not cles_a_corriger:
            return False   # v22 : site injoignable -> nouvel essai automatique

    installe = cfg.get('efb_installe', {})
    a_faire = [c for c in communautes
               if installe.get(c) != version or not os.path.isdir(os.path.join(c, NOM_PAQUET_EFB, *DOSSIER_APP_EFB))] if version else []
    cles_a_corriger = [c for c in cles_a_corriger if c not in a_faire]
    if not a_faire and not cles_a_corriger:
        return
    # v21 : jamais pendant que le simulateur tourne (la tablette disparaissait jusqu'au redemarrage)
    if reporter_si_msfs_ouvert("tablette", installer_app_efb,
                               message_attente("de la tablette", version) if a_faire else
                               "⏳ La clé de la tablette doit être mise à jour : elle le sera dès que vous fermerez le simulateur "
                               "(laissez le traqueur ouvert).",
                               "de la tablette" if a_faire else "de la clé de la tablette", version if a_faire else None):
        return
    for communaute in cles_a_corriger:
        with open(os.path.join(communaute, NOM_PAQUET_EFB, *DOSSIER_APP_EFB, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"api_token": API_TOKEN}, f)
        regenerer_layout(os.path.join(communaute, NOM_PAQUET_EFB))
        print("🔑 Clé API de la tablette EFB mise à jour.")
    if not a_faire:
        return

    print(f"📲 Installation de l'app AeroClubManager dans la tablette EFB de MSFS (version {version})...")
    r = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package", "api_token": API_TOKEN}, timeout=60)
    r.raise_for_status()
    if reporter_si_msfs_ouvert("tablette", installer_app_efb, message_attente("de la tablette", version), "de la tablette", version):
        return   # simulateur ouvert pendant le telechargement
    tmp = tempfile.mkdtemp(prefix="acm_efb_")
    try:
        zipfile.ZipFile(io.BytesIO(r.content)).extractall(tmp)
        source = os.path.join(tmp, NOM_PAQUET_EFB)
        for communaute in a_faire:
            cible = os.path.join(communaute, NOM_PAQUET_EFB)
            if os.path.isdir(cible):
                shutil.rmtree(cible)
            shutil.copytree(source, cible)
            with open(os.path.join(cible, *DOSSIER_APP_EFB, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"api_token": API_TOKEN}, f)
            regenerer_layout(cible)
            installe[communaute] = version
            print(f"✅ App EFB installée dans {cible} (visible dans la tablette au prochain démarrage de MSFS).")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    cfg['efb_installe'] = installe
    sauver_config(cfg)


# v22 : simulateur en train de se fermer au lancement du traqueur : on attend la fin (60 s au plus) avant de decider
if getattr(sys, 'frozen', False):
    try:
        attendre_fermeture_simulateur()
    except Exception:
        pass
# v22 : une installation impossible pour l'instant (site injoignable, dossier illisible, erreur) est refaite toute seule
lancer_installation("tablette", installer_app_efb, "de la tablette")


NOM_PAQUET_FX = "aeroclubmanager-fx"


def installer_effets_mission():
    """Installe (ou met a jour) le paquet des effets de mission : feux, fumigenes de guidage et de vent."""
    if not getattr(sys, 'frozen', False):
        return
    import io
    import shutil
    import tempfile
    import zipfile

    cfg = charger_config()
    dossiers = dossiers_msfs(cfg)   # v18 : dossiers verifies (UserCfg.opt, jamais WindowsApps)
    communautes = [c for c in (dossier_community(d) for d in dossiers) if c]
    if not communautes:
        return community_introuvable(dossiers)   # v22 : simulateur trouve mais Community illisible -> a refaire
    try:
        version = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package_info", "name": "fx", "api_token": API_TOKEN}, timeout=10).json().get("version")
    except Exception:
        return False   # v22 : site injoignable -> nouvel essai automatique
    if not version:
        return

    installe = cfg.get('fx_installe', {})
    a_faire = [c for c in communautes
               if installe.get(c) != version or not os.path.isdir(os.path.join(c, NOM_PAQUET_FX, "SimObjects"))]
    if not a_faire:
        return
    if reporter_si_msfs_ouvert("effets", installer_effets_mission, message_attente("des effets de mission (feux, fumigènes)", version),
                               "des effets de mission (feux, fumigènes)", version):
        return

    print(f"🔥 Installation des effets de mission (feux, fumigènes) dans MSFS (version {version})...")
    r = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package", "name": "fx", "api_token": API_TOKEN}, timeout=60)
    r.raise_for_status()
    if reporter_si_msfs_ouvert("effets", installer_effets_mission, message_attente("des effets de mission (feux, fumigènes)", version),
                               "des effets de mission (feux, fumigènes)", version):
        return   # simulateur ouvert pendant le telechargement
    tmp = tempfile.mkdtemp(prefix="acm_fx_")
    try:
        zipfile.ZipFile(io.BytesIO(r.content)).extractall(tmp)
        source = os.path.join(tmp, NOM_PAQUET_FX)
        for communaute in a_faire:
            cible = os.path.join(communaute, NOM_PAQUET_FX)
            if os.path.isdir(cible):
                shutil.rmtree(cible)
            shutil.copytree(source, cible)
            regenerer_layout(cible)
            installe[communaute] = version
            print(f"✅ Effets de mission installés dans {cible} (actifs au prochain démarrage de MSFS).")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    cfg['fx_installe'] = installe
    sauver_config(cfg)


lancer_installation("effets", installer_effets_mission, "des effets de mission (feux, fumigènes)")


# v29 (02/11/2026, fermes pour tous) : paquet « Pistes des pilotes » : pistes en herbe des fermes et helipads que les pilotes ont
# inscrits sur les cartes du simulateur (carte du monde, GPS, depart possible dessus). Compile chaque nuit sur le PC du proprietaire,
# quelques Ko ; remplace a chaque nouvelle version, seulement simulateur ferme (MSFS ne lit les paquets qu'au demarrage).
NOM_PAQUET_PISTES = "aeroclubmanager-pistes"


def installer_pistes_pilotes():
    """Installe (ou met a jour) le paquet des pistes et helipads inscrits par les pilotes du club."""
    if not getattr(sys, 'frozen', False):
        return
    import io
    import shutil
    import tempfile
    import zipfile

    cfg = charger_config()
    dossiers = dossiers_msfs(cfg)
    communautes = [c for c in (dossier_community(d) for d in dossiers) if c]
    if not communautes:
        return community_introuvable(dossiers)
    try:
        version = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package_info", "name": "pistes", "api_token": API_TOKEN}, timeout=10).json().get("version")
    except Exception:
        return False   # site injoignable -> nouvel essai automatique
    if not version:
        return         # fonction pas encore en ligne : rien a installer
    installe = cfg.get('pistes_installe', {})
    a_faire = []
    for c in communautes:
        try:
            with open(os.path.join(c, NOM_PAQUET_PISTES, "manifest.json"), encoding="utf-8") as f:
                deja = json.load(f).get("package_version")
        except Exception:
            deja = None
        if deja != version:
            a_faire.append(c)
    if not a_faire:
        return
    quoi = "des pistes des pilotes (cartes du simulateur)"
    if reporter_si_msfs_ouvert("pistes", installer_pistes_pilotes, message_attente(quoi, version), quoi, version):
        return
    print(f"🗺️ Installation des pistes et hélipads des pilotes dans MSFS (version {version})...")
    r = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package", "name": "pistes", "api_token": API_TOKEN}, timeout=60)
    r.raise_for_status()
    if reporter_si_msfs_ouvert("pistes", installer_pistes_pilotes, message_attente(quoi, version), quoi, version):
        return
    tmp = tempfile.mkdtemp(prefix="acm_pistes_")
    try:
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            # seulement le dossier du paquet, jamais un chemin qui en sort
            noms = [n for n in z.namelist() if n.startswith(NOM_PAQUET_PISTES + "/") and ".." not in n]
            z.extractall(tmp, members=noms)
        source = os.path.join(tmp, NOM_PAQUET_PISTES)
        if not os.path.isfile(os.path.join(source, "manifest.json")):
            print("⚠️ Paquet des pistes incomplet : rien n'est remplacé.")
            return
        for communaute in a_faire:
            cible = os.path.join(communaute, NOM_PAQUET_PISTES)
            if os.path.isdir(cible):
                shutil.rmtree(cible)
            shutil.copytree(source, cible)
            regenerer_layout(cible)
            installe[communaute] = version
            print(f"✅ Pistes des pilotes installées dans {cible} (sur la carte au prochain démarrage de MSFS).")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    cfg['pistes_installe'] = installe
    sauver_config(cfg)


lancer_installation("pistes", installer_pistes_pilotes, "des pistes des pilotes (cartes du simulateur)")


NOM_PAQUET_PERSOS = "aeroclubmanager-persos"


def installer_personnages():
    """Installe (ou met a jour) le paquet des personnages et vehicules AeroClubManager (passagers, parachutistes,
    mecano, navette, camion-citerne, voiles...). v35 : recu en parties de moins de 1 Go (acm_paquet) ; telecharge dans un fichier temporaire (progression
    en %), et seulement quand MSFS est ferme (ses fichiers sont verrouilles pendant le jeu)."""
    if not getattr(sys, 'frozen', False):
        return
    import shutil
    import tempfile
    import zipfile

    cfg = charger_config()
    dossiers = dossiers_msfs(cfg)   # v18 : dossiers verifies (UserCfg.opt, jamais WindowsApps)
    communautes = [c for c in (dossier_community(d) for d in dossiers) if c]
    if not communautes:
        return community_introuvable(dossiers)   # v22 : simulateur trouve mais Community illisible -> a refaire
    try:
        info = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package_info", "name": "persos", "api_token": API_TOKEN}, timeout=10).json()
        version = info.get("version")
    except Exception:
        return False   # v22 : site injoignable -> nouvel essai automatique
    if not version:
        return
    installe = cfg.get('persos_installe', {})
    a_faire = []
    for c in communautes:
        manifeste = os.path.join(c, NOM_PAQUET_PERSOS, "manifest.json")
        try:
            with open(manifeste, encoding="utf-8") as f:
                deja = json.load(f).get("package_version")
        except Exception:
            deja = installe.get(c)
        if deja != version:
            a_faire.append(c)
    if not a_faire:
        return
    if reporter_si_msfs_ouvert("personnages", installer_personnages, message_attente("des personnages et véhicules", version),
                               "des personnages et véhicules", version):
        return
    parties = acm_paquet.parties_valides(info, version)
    if not parties:
        raise RuntimeError("le site n'annonce pas les parties du paquet")
    details = info["parties"]
    octets = int(details["octets"]); a_recevoir = sum(int(p["taille"]) for p in parties)
    tmp = tempfile.mkdtemp(prefix="acm_persos_")
    try:
        dossier_parties = os.path.join(DOSSIER_TRAQUEUR, "telechargements_paquets")
        os.makedirs(dossier_parties, exist_ok=True)
        acm_paquet.verifier_place(dossier_parties, a_recevoir + 200_000_000, "pour le téléchargement")
        acm_paquet.verifier_place(tmp, octets + 500_000_000, "sur le disque de Windows")
        print(f"🧍 Téléchargement des personnages et véhicules AeroClubManager (version {version}, "
              f"{a_recevoir / 1e9:.1f} Go en {len(parties)} parties — patientez)...")
        try:
            zips = acm_paquet.telecharger(requests, f"{BASE_URL}/api_efb.php",
                                          {"action": "package", "name": "persos", "api_token": API_TOKEN}, parties, dossier_parties, msfs_ouvert, print)
        except acm_paquet.SimulateurOuvert:
            zips = None   # simulateur demarre pendant le telechargement : les parties recues sont gardees
        if reporter_si_msfs_ouvert("personnages", installer_personnages, message_attente("des personnages et véhicules", version),
                               "des personnages et véhicules", version):
            return   # simulateur ouvert pendant le telechargement : rien n'est remplace
        if zips is None:
            return False
        acm_paquet.assembler(zips, tmp, NOM_PAQUET_PERSOS, details)
        source = os.path.join(tmp, NOM_PAQUET_PERSOS)
        for communaute in a_faire:
            cible = os.path.join(communaute, NOM_PAQUET_PERSOS)
            acm_paquet.verifier_place(communaute, octets + 200_000_000 - acm_paquet.taille_dossier(cible), "sur le disque du simulateur")
            if os.path.isdir(cible):
                shutil.rmtree(cible)
            shutil.copytree(source, cible)
            regenerer_layout(cible)
            installe[communaute] = version
            print(f"✅ Personnages et véhicules installés dans {cible} (visibles au prochain démarrage de MSFS).")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(dossier_parties, ignore_errors=True)   # tout est installe : les parties ne servent plus
    cfg['persos_installe'] = installe
    sauver_config(cfg)


lancer_installation("personnages", installer_personnages, "des personnages et véhicules")


# v37 (25/12/2026) : l'installation AUTOMATIQUE des avions ACM 400 (v15 à v36) est supprimée, à la demande du propriétaire : un avion
# AeroClubManager n'est installé que si le pilote l'a choisi sur le site (acm_avions.py, démarré plus bas).


# v31 (05/12/2026) : décors par secteurs (scène fixe) choisis par le pilote dans la tablette (Vie au sol > Décors) : téléchargés
# (reprise après coupure, empreinte vérifiée), installés dans Community, secteurs décochés rangés à côté (récupérables 14 jours),
# marge disque gardée ; tout se fait dans un fil à part (acm_secteurs.py), JAMAIS pendant que le simulateur tourne ; place libre
# et état renvoyés au site toutes les 10 min. Simulateur 2024 seulement (les décors sont faits pour lui).
# v32 (07/12/2026) : décors de SAISON (arbres en fleurs, verts, roux, nus ; vignes ; bottes l'été et l'automne) : le paquet de la
# saison du mois est installé avec la bibliothèque sans modèles saisonniers, changé au passage d'une saison, simulateur fermé.
import acm_secteurs


def community_secteurs():
    for d in acm_secteurs.dossiers_2024(dossiers_msfs(charger_config())):
        c = dossier_community(d)
        if c:
            return c
    return None


if getattr(sys, 'frozen', False):
    try:
        SECTEURS = acm_secteurs.Secteurs(BASE_URL, API_TOKEN, requests, journal, msfs_ouvert, community_secteurs, DOSSIER_TRAQUEUR,
                                         version_traqueur=VERSION_ACTUELLE)
        SECTEURS.demarrer()
    except Exception as _e_sect:
        journal(f"⚠️ Décors par secteurs indisponibles ({_e_sect}). Le traqueur fonctionne normalement.")

# v37 (25/12/2026) : avions AeroClubManager CHOISIS par le pilote sur le site (« Mes avions » > « Les avions AeroClubManager »). Sans
# choix de sa part, rien n'est téléchargé. Installation, changement de modèles et retrait : simulateur fermé, dans un fil à part.
import acm_avions

if getattr(sys, 'frozen', False):
    try:
        _anciens_acm = charger_config().get('acm400_installe')
        AVIONS = acm_avions.Avions(BASE_URL, API_TOKEN, requests, journal, msfs_ouvert, community_secteurs, DOSSIER_TRAQUEUR,
                                   version_traqueur=VERSION_ACTUELLE, anciens=list(_anciens_acm) if isinstance(_anciens_acm, dict) else [])
        AVIONS.demarrer()
    except Exception as _e_av:
        journal(f"⚠️ Avions AeroClubManager indisponibles ({_e_av}). Le traqueur fonctionne normalement.")


DOSSIER_SOL = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), 'services_sol')


def programmes_sol_en_cours(noms=None):
    """v21 : noms des programmes du dossier services_sol (ou de « noms ») en cours d'execution ; vide si aucun."""
    noms = {n.lower() for n in (noms or ())} | {"acmsol.exe", "acmpilotage.exe"}
    try:
        noms |= {n.lower() for n in os.listdir(DOSSIER_SOL) if n.lower().endswith(".exe")}
    except Exception:
        pass
    try:
        import subprocess
        sortie = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, creationflags=0x08000000, timeout=15).stdout   # v41
    except Exception:
        return []
    en_cours = set()
    for ligne in sortie.splitlines():
        nom = ligne.split('","', 1)[0].strip().strip('"').lower()
        if nom in noms:
            en_cours.add(nom)
    return sorted(en_cours)


# v24 : (24/10) la mise a jour des services au sol n'etait jamais installee, simulateur ferme, tant que la fenetre des
# commandes de tir (AcmCommandes.exe) restait ouverte. Simulateur ferme, NOS programmes du dossier services_sol sont
# fermes proprement (WM_CLOSE / taskkill sans /F, puis /F apres 5 s), uniquement par PID, jamais par nom d'image.
PROGRAMMES_SOL_ACM = ("acmcommandes.exe", "acmpilotage.exe", "acmsol.exe", "acmsaut.exe", "acmpanneaux.exe", "acmavion.exe")   # v30 : panneaux
FICHIER_MAJ_SOL = "maj_sol_en_attente.txt"   # lu par AcmCommandes.exe au demarrage (version prete, pas encore installee)


def marquer_maj_sol(version):
    """v24 : services_sol/maj_sol_en_attente.txt contient la version en attente ; supprime si version est None."""
    chemin = os.path.join(DOSSIER_SOL, FICHIER_MAJ_SOL)
    try:
        if version:
            if os.path.isdir(DOSSIER_SOL):
                with open(chemin, "w", encoding="utf-8") as f:
                    f.write(str(version))
        elif os.path.exists(chemin):
            os.remove(chemin)
    except OSError:
        pass


def _chemin_processus(pid):
    """v24 : chemin complet de l'exe d'un processus (None s'il est illisible)."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD))
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        h = k32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            tampon = ctypes.create_unicode_buffer(32768)
            taille = wintypes.DWORD(32768)
            if k32.QueryFullProcessImageNameW(h, 0, tampon, ctypes.byref(taille)):
                return tampon.value
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return None


def _lire_tasklist(*filtre):
    """v24 : lignes CSV de tasklist (nom, PID, ...)."""
    import csv
    import subprocess
    sortie = subprocess.run(["tasklist", *filtre, "/FO", "CSV", "/NH"], capture_output=True, text=True,
                            creationflags=0x08000000, timeout=15).stdout or ""   # v41 : limite de temps
    return [l for l in csv.reader(sortie.splitlines()) if len(l) >= 2]


def processus_sol(chemin_de=None):
    """v24 : [(nom, pid)] des programmes de NOTRE dossier services_sol en cours d'execution. Chemin de l'exe lisible :
    retenu seulement s'il est dans DOSSIER_SOL ; illisible : seulement les 4 programmes ACM connus. Jamais un autre."""
    dossier = os.path.normcase(os.path.abspath(DOSSIER_SOL))
    noms = set(PROGRAMMES_SOL_ACM)
    try:
        noms |= {n.lower() for n in os.listdir(DOSSIER_SOL) if n.lower().endswith(".exe")}
    except Exception:
        pass
    try:
        lignes = _lire_tasklist()
    except Exception:
        return []
    trouves = []
    for ligne in lignes:
        nom = ligne[0].strip()
        if nom.lower() not in noms:
            continue
        try:
            pid = int(ligne[1].strip())
        except ValueError:
            continue
        if pid <= 4 or pid == os.getpid():
            continue
        chemin = (chemin_de or _chemin_processus)(pid)
        if chemin:
            if os.path.normcase(os.path.dirname(os.path.abspath(chemin))) != dossier:
                continue   # meme nom, mais pas notre programme : jamais touche
        elif nom.lower() not in PROGRAMMES_SOL_ACM:
            continue
        trouves.append((nom, pid))
    return trouves


def _poster_wm_close(pid):
    """v24 : demande la fermeture (WM_CLOSE) des fenetres visibles du processus « pid ». Renvoie le nombre de fenetres."""
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        fenetres = []
        PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        u32.IsWindowVisible.argtypes = (wintypes.HWND,)
        u32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u32.EnumWindows.argtypes = (PROC, wintypes.LPARAM)

        def chaque(hwnd, _l):
            proprietaire = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(proprietaire))
            if proprietaire.value == int(pid) and u32.IsWindowVisible(hwnd):
                fenetres.append(hwnd)
            return True
        u32.EnumWindows(PROC(chaque), 0)
        for hwnd in fenetres:
            u32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE
        return len(fenetres)
    except Exception:
        return 0


def _taskkill(pid, force=False):
    """v24 : taskkill par PID (jamais par nom d'image). Renvoie (code, texte)."""
    import subprocess
    try:
        r = subprocess.run(["taskkill", "/PID", str(int(pid))] + (["/F"] if force else []), capture_output=True, text=True,
                           creationflags=0x08000000, timeout=15)   # v41 : limite de temps
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return -1, str(e)


def _pid_vivant(pid):
    try:
        return any(l[1].strip() == str(int(pid)) for l in _lire_tasklist("/FI", f"PID eq {int(pid)}"))
    except Exception:
        return False


def _texte_fermeture(nom):
    base = os.path.splitext(nom)[0]
    if nom.lower() == "acmcommandes.exe":
        return "🔧 Fermeture de la fenêtre des commandes pour installer la mise à jour…"
    de = "d'" if base[:1].lower() in "aeiouyh" else "de "
    return f"🔧 Fermeture {de}{base} (programme des services au sol) pour installer la mise à jour…"


def liberer_programmes_sol(attente=5.0):
    """v24 : simulateur ferme, ferme NOS programmes du dossier services_sol pour pouvoir remplacer leurs fichiers.
    Fermeture propre (WM_CLOSE pour la fenetre des commandes, taskkill sans /F), puis /F apres « attente » secondes.
    Renvoie (ok, raison, noms fermes en minuscules). ok False : un programme a resiste (message clair au journal)."""
    procs = processus_sol()
    if not procs:
        return True, None, []
    for nom, pid in procs:
        journal(_texte_fermeture(nom))
        if nom.lower() != "acmcommandes.exe" or not _poster_wm_close(pid):
            _taskkill(pid, False)
    restants = list(procs)
    fin = time.time() + attente
    while restants:
        restants = [(n, p) for n, p in restants if _pid_vivant(p)]
        if not restants or time.time() >= fin:
            break
        time.sleep(0.25)
    refus = {}
    for nom, pid in restants:
        code, texte = _taskkill(pid, True)
        if code != 0 and texte:
            refus[pid] = texte
    fin = time.time() + 3
    while restants:
        restants = [(n, p) for n, p in restants if _pid_vivant(p)]
        if not restants or time.time() >= fin:
            break
        time.sleep(0.25)
    fermes = sorted({n.lower() for n, p in procs if (n, p) not in restants})
    if not restants:
        return True, None, fermes
    for nom, pid in restants:
        detail = f" (Windows : {refus[pid]})" if pid in refus else ""
        if nom.lower() == "acmcommandes.exe":
            quoi_faire = ("Fermez la fenêtre « Commandes de tir AeroClubManager » (croix en haut à droite) ; la mise à jour "
                          "se fera ensuite toute seule. Si elle n'apparaît pas, redémarrez l'ordinateur.")
        else:
            quoi_faire = (f"Fermez {nom} dans le Gestionnaire des tâches (Ctrl+Maj+Échap) ; la mise à jour se fera ensuite "
                          f"toute seule. Si cela ne suffit pas, redémarrez l'ordinateur.")
        journal(f"⚠️ Mise à jour des services au sol bloquée : {nom} (PID {pid}) refuse de se fermer{detail}. {quoi_faire}")
    raison = ", ".join(f"{n} (PID {p}) toujours ouvert" for n, p in restants)
    return False, raison, fermes


def _sol_bloque(version, raison):
    """v24 : mise a jour des services au sol remise a plus tard, toujours avec sa raison."""
    marquer_maj_sol(version)
    reporter_maj("services au sol", installer_services_sol,
                 f"⚠️ Installation des services au sol {version} impossible pour l'instant ({raison}) : nouvel essai "
                 f"automatique dans 30 s (le traqueur fonctionne normalement).", "des services au sol", version, raison)
    return False


def installer_services_sol():
    """Telecharge (ou met a jour) le programme des services au sol, a cote du traqueur. v21 : reporte tant qu'un de ses
    programmes tourne (l'ecrire en marche echouerait a moitie)."""
    if not getattr(sys, 'frozen', False):
        return
    import io
    import zipfile
    cfg = charger_config()
    try:
        version = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package_info", "name": "sol", "api_token": API_TOKEN}, timeout=10).json().get("version")
    except Exception:
        return False   # v22 : site injoignable -> nouvel essai automatique
    if not version:
        return
    if (cfg.get('sol_installe') == version and os.path.isfile(os.path.join(DOSSIER_SOL, 'AcmSol.exe'))
            and os.path.isfile(os.path.join(DOSSIER_SOL, 'AcmPilotage.exe'))):
        marquer_maj_sol(None)
        return
    marquer_maj_sol(version)   # v24 : AcmCommandes.exe annonce la mise a jour en attente
    fermes = set()

    def liberer(noms=None):
        """None : rien ne bloque ; « reporte » : simulateur ouvert ; sinon la raison du blocage."""
        # v21 : jamais pendant qu'un de ses programmes tourne (AcmSol, AcmPilotage... lances par le traqueur)
        if not programmes_sol_en_cours(noms):
            return None
        if msfs_ouvert():   # simulateur ouvert : rien n'est ferme, la mise a jour attend sa fermeture
            reporter_maj("services au sol", installer_services_sol, message_attente("des services au sol", version),
                         "des services au sol", version)
            return "reporte"
        ok, raison, noms_fermes = liberer_programmes_sol()   # v24 : simulateur ferme, nos programmes sont fermes
        fermes.update(noms_fermes)
        return None if ok else raison
    bloque = liberer()
    if bloque == "reporte":
        return
    if bloque:
        return _sol_bloque(version, bloque)
    print(f"🚗 Installation des services au sol (véhicules et passagers à l'embarquement, version {version})...")
    r = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "package", "name": "sol", "api_token": API_TOKEN}, timeout=60)
    r.raise_for_status()
    os.makedirs(DOSSIER_SOL, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        exes = {os.path.basename(i.filename).lower() for i in z.infolist() if i.filename.lower().endswith('.exe')}
        bloque = liberer(exes)
        if bloque == "reporte":
            return
        if bloque:
            return _sol_bloque(version, bloque)
        for info in z.infolist():
            nom = info.filename.split('/', 1)[-1]
            if not nom or info.is_dir():
                continue
            chemin = os.path.join(DOSSIER_SOL, os.path.basename(nom))
            try:
                with open(chemin, 'wb') as f:
                    f.write(z.read(info))
            except OSError as e:   # v24 : fichier verrouille (programme encore ouvert, antivirus...) : jamais en silence
                journal(f"⚠️ Impossible d'écrire le fichier « {chemin} » ({type(e).__name__} : {e}). Un programme "
                        f"l'utilise encore : fermez-le (ou attendez la fin de l'analyse de l'antivirus) ; la mise à jour "
                        f"se refera toute seule. Si cela continue, redémarrez l'ordinateur.")
                return _sol_bloque(version, f"fichier {os.path.basename(chemin)} verrouillé")
    cfg['sol_installe'] = version
    sauver_config(cfg)
    marquer_maj_sol(None)
    print("✅ Services au sol installés.")
    if "acmcommandes.exe" in fermes:   # v24 : la fenetre des commandes fermee pour la mise a jour est rouverte
        try:
            ouvrir_commandes(DOSSIER_SOL)
            print("🎮 Fenêtre des commandes de tir rouverte.")
        except Exception:
            pass


lancer_installation("services au sol", installer_services_sol, "des services au sol")

# v23 : commandes de tir (frappe air-sol) : raccourci sur le bureau (une fois) et rappel de la touche C
try:
    if getattr(sys, 'frozen', False):
        _cfg_cmd = charger_config()
        if creer_raccourci_commandes(_cfg_cmd, os.path.abspath(sys.argv[0]), DOSSIER_SOL):
            sauver_config(_cfg_cmd)
            print("🎮 Raccourci « Commandes AeroClubManager » créé sur le bureau (touches et boutons de manette pour le tir).")
    if os.path.isfile(os.path.join(DOSSIER_SOL, 'AcmCommandes.exe')):
        print("🎮 Commandes de tir : appuyez sur C dans cette fenêtre (ou raccourci « Commandes AeroClubManager » du bureau).")
except Exception:
    pass


def signaler_installation_terminee():
    """Second contact, une fois les paquets installes : la page du site affiche ce qui est en place."""
    cfg = charger_config()
    dossiers = dossiers_msfs(cfg)   # v18 : dossiers verifies (UserCfg.opt, jamais WindowsApps)
    communautes = [c for c in (dossier_community(d) for d in dossiers) if c]
    paquets = {}
    for cle, nom in acm_installation.PAQUETS_TRAQUEUR.items():
        paquets[nom] = any(os.path.isdir(os.path.join(c, nom)) for c in communautes)
    paquets['services_sol'] = os.path.isfile(os.path.join(DOSSIER_SOL, 'AcmSol.exe'))
    acm_installation.envoyer_contact(requests, BASE_URL, API_TOKEN, VERSION_ACTUELLE, "pret",
                                     [n for n, _d in acm_installation.detecter_msfs()], bool(communautes), paquets)


try:
    signaler_installation_terminee()
except Exception:
    pass


class ServicesSol:
    """Au depart d'une mission, avion immobile au sol sur l'aerodrome de depart : lance AcmSol.exe une seule fois
    par mission (vehicule qui arrive par le reseau de circulation, passagers qui embarquent a l'ouverture de la porte,
    poids ajoute a l'avion)."""

    def __init__(self):
        self.proc = None
        self.immobile_depuis = None
        self.dernier_check = 0.0

    def maj(self, lat, lon, au_sol, vitesse_sol):
        if self.proc is not None:
            if self.proc.poll() is None:
                return  # services au sol en cours
            self.proc = None
            try:
                with open(os.path.join(DOSSIER_SOL, 'resultat.json'), encoding='utf-8') as f:
                    r = json.load(f)
                if r.get('ok'):
                    print(f"✅ Embarquement terminé : {r.get('walkers_boarded', 0)} passager(s) à pied, poids ajouté : {'oui' if r.get('payload_set') else 'non'}.")
                elif r.get('erreur'):
                    print(f"⚠️ Services au sol interrompus : {r.get('erreur')}")
            except Exception:
                pass
        if not au_sol or vitesse_sol > 1 or abs(lat) < 0.01:
            self.immobile_depuis = None
            return
        if self.immobile_depuis is None:
            self.immobile_depuis = time.time()
        if time.time() - self.immobile_depuis < 8 or time.time() - self.dernier_check < 15:
            return
        self.dernier_check = time.time()
        exe = os.path.join(DOSSIER_SOL, 'AcmSol.exe')
        if not os.path.isfile(exe):
            return
        try:
            d = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "ground_ops", "api_token": API_TOKEN}, timeout=5).json()
        except Exception:
            return
        cle = d.get('key') or ''
        if not cle:
            return
        cfg = charger_config()
        faites = cfg.get('sol_fait', [])
        if cle in faites:
            return  # embarquement deja fait pour cette mission
        dep = d.get('departure')
        if dep and calculer_distance_km(lat, lon, dep['lat'], dep['lon']) > 5:
            return  # pas encore sur l'aerodrome de depart de la mission
        params = dict(d.get('params') or {})
        params['result'] = os.path.join(DOSSIER_SOL, 'resultat.json')
        with open(os.path.join(DOSSIER_SOL, 'parametres.json'), 'w', encoding='utf-8') as f:
            json.dump(params, f)
        import subprocess
        self.proc = subprocess.Popen([exe, os.path.join(DOSSIER_SOL, 'parametres.json')], cwd=DOSSIER_SOL, creationflags=0x08000000)
        cfg['sol_fait'] = (faites + [cle])[-20:]
        sauver_config(cfg)
        print(f"🚗 Services au sol pour « {d.get('label', 'la mission')} » : le véhicule arrive, ouvrez la porte pour l'embarquement ({params.get('pax_total', 0)} passager(s)).")


class EffetsMission:
    """Feux et fumigenes des missions speciales (incendie, ravitaillement), poses dans le simulateur.
    Ils passent par une connexion SimConnect dediee : la fermer retire d'un coup tous les objets
    qu'elle a crees. Le serveur decrit les effets a afficher ; une nouvelle "cle" (par exemple le
    feu qui passe de grand a moyen apres un largage) remplace l'ensemble des effets."""

    def __init__(self):
        self.sc = None
        self.cle = None
        self.dernier_check = 0.0

    def fermer(self):
        if self.sc is not None:
            try:
                self.sc.exit()
            except Exception:
                pass
            self.sc = None

    def reinitialiser(self):
        """Apres une reconnexion a MSFS : les anciens objets ont disparu, il faudra les recreer."""
        self.sc = None
        self.cle = None
        self.dernier_check = 0.0

    def mettre_a_jour(self):
        if time.time() - self.dernier_check < 10:
            return
        self.dernier_check = time.time()
        try:
            d = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "mission_fx", "api_token": API_TOKEN}, timeout=5).json()
        except Exception:
            return  # serveur injoignable : on garde les effets actuels
        if d.get("status") != "success":
            return
        cle = d.get("key") or ""
        if cle == self.cle:
            return
        self.cle = cle
        self.fermer()
        effets = d.get("effects") or []
        if not effets:
            return
        from SimConnect import SimConnect
        from SimConnect.Enum import SIMCONNECT_DATA_INITPOSITION
        self.sc = SimConnect()
        for i, e in enumerate(effets):
            # OnGround=1 : le simulateur pose l'objet sur le relief, quelle que soit l'altitude donnee
            pos = SIMCONNECT_DATA_INITPOSITION(float(e["lat"]), float(e["lon"]), float(e.get("alt_ft", 0)), 0.0, 0.0, 0.0, 1, 0)
            self.sc.dll.AICreateSimulatedObject(self.sc.hSimConnect, str(e["title"]).encode("ascii", "ignore"), pos, 1000 + i)
        print(f"🔥 {len(effets)} effet(s) de mission placé(s) dans le simulateur : {d.get('label', '')}")


# Pannes reelles : le site simule l'usure des pieces ; une piece a bout de souffle declenche la vraie panne dans MSFS
PANNES_EVENEMENTS = {
    'moteur': 'TOGGLE_ENGINE1_FAILURE', 'electrique': 'TOGGLE_ELECTRICAL_FAILURE', 'pitot': 'TOGGLE_PITOT_BLOCKAGE',
    'statique': 'TOGGLE_STATIC_PORT_BLOCKAGE', 'depression': 'TOGGLE_VACUUM_FAILURE', 'hydraulique': 'TOGGLE_HYDRAULIC_FAILURE',
    'freins': 'TOGGLE_TOTAL_BRAKE_FAILURE',
}
PANNES_NOMS = {
    'moteur': 'panne moteur', 'electrique': 'panne électrique', 'pitot': 'tube de Pitot obstrué (anémomètre faux)',
    'statique': 'prise statique bouchée (altimètre et variomètre faux)', 'depression': 'pompe à vide HS (horizon et conservateur de cap)',
    'hydraulique': 'fuite hydraulique', 'freins': 'freins inopérants',
}


class PannesReelles:
    """Declenche une fois chaque panne annoncee par le serveur (le serveur ne l'annonce aussi qu'une fois par vol)."""

    def __init__(self):
        self.faites = set()

    def appliquer(self, sim, pannes):
        for code in pannes or []:
            if code in self.faites or code not in PANNES_EVENEMENTS:
                continue
            self.faites.add(code)
            try:
                from SimConnect.EventList import Event
                Event(PANNES_EVENEMENTS[code].encode(), sim)()
                print(f"\n🚨 PANNE RÉELLE : {PANNES_NOMS[code]} ! (pièce trop usée d'après l'atelier) Gérez la situation et posez-vous.")
            except Exception as e:
                print(f"⚠️ Impossible de déclencher la panne {code} dans MSFS ({e}).")


class Pilotage:
    """Missions speciales avec objets animes (planeur remorque, banderole, ailiers de patrouille, avion suspect) :
    lance AcmPilotage.exe avec les parametres donnes par le site, l'arrete quand la mission se termine."""

    def __init__(self):
        self.proc = None
        self.cle = ''
        self.dernier = 0.0
        self.relances = 0

    def arreter(self):
        if self.proc is None:
            return
        try:
            open(os.path.join(DOSSIER_SOL, 'stop_pilotage'), 'w').close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=6)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None

    def reinitialiser(self):
        """Apres une reconnexion a MSFS : les objets ont disparu, il faudra relancer le programme."""
        self.arreter()
        self.cle = ''

    def maj(self):
        if time.time() - self.dernier < 10:
            return
        self.dernier = time.time()
        exe = os.path.join(DOSSIER_SOL, 'AcmPilotage.exe')
        if not os.path.isfile(exe):
            return
        try:
            d = requests.get(f"{BASE_URL}/api_efb.php", params={"action": "pilotage", "api_token": API_TOKEN}, timeout=5).json()
        except Exception:
            return
        if d.get('status') != 'success':
            return
        cle = d.get('key') or ''
        en_cours = self.proc is not None and self.proc.poll() is None
        if cle == self.cle and (en_cours or not cle):
            return
        if cle == self.cle and not en_cours:
            # Le programme s'est arrete (simulateur recharge ?) : on le relance, 3 fois au plus
            self.relances += 1
            if self.relances > 3:
                return
        else:
            self.relances = 0
        self.arreter()
        self.cle = cle
        if not cle:
            print("🎮 Fin de la mission : objets animés retirés du simulateur.")
            return
        with open(os.path.join(DOSSIER_SOL, 'pilotage.json'), 'w', encoding='utf-8') as f:
            json.dump(d, f)
        import subprocess
        self.proc = subprocess.Popen([exe, os.path.join(DOSSIER_SOL, 'pilotage.json')], cwd=DOSSIER_SOL, creationflags=0x08000000)
        print(f"🎮 Objets de mission animés dans MSFS : {d.get('label', '')}")


# v34 (22/12/2026) : accident annonce par le simulateur, envoye au site jusqu'a sa reponse (acm_accident.py)
import acm_accident


def _envoyer_accident(corps):
    r = requests.post(f"{BASE_URL}/api_crash.php", data=dict(corps, api_token=API_TOKEN), timeout=5)
    return r.json() if r.ok else {}


accident = acm_accident.Accident(DOSSIER_TRAQUEUR, _envoyer_accident)


def connecter_simconnect():
    """Attend que MSFS 2020/2024 soit lancé et prêt, en réessayant en continu
    (au lieu d'un essai unique au démarrage qui échoue si le traqueur est lancé avant le simulateur)."""
    from SimConnect import SimConnect, AircraftRequests
    tentative = 0
    while True:
        # v22 : mises a jour en attente essayees AVANT chaque connexion aussi (toutes les 10 s au plus)
        try:
            installer_maj_en_attente(intervalle=10)
        except Exception:
            pass
        if 'accident' in globals():
            accident.maj()   # v34 : simulateur ferme juste apres l'accident : l'envoi continue
        if 'SURVEILLANCE' in globals():   # (absente quand les tests chargent cette fonction seule)
            SURVEILLANCE.verifier()   # v25 : fichiers effaces pendant l'attente du simulateur -> redemarrage
        try:
            sim = ouvrir_simconnect(SimConnect, DELAI_SIMCONNECT)   # v22 : ne peut plus rester bloque si le simulateur se ferme
            aq = AircraftRequests(sim, _time=50)
            if 'accident' in globals():
                accident.brancher(sim)
            print("✅ Connexion à SimConnect (MSFS) initialisée avec succès !")
            return sim, aq
        except Exception as e:
            tentative += 1
            # v21 : simulateur ferme pendant que le traqueur attend : les mises a jour mises de cote s'installent maintenant
            try:
                installer_maj_en_attente(intervalle=10)
            except Exception:
                pass
            if tentative == 1:
                print("⏳ MSFS n'est pas encore lancé (ou pas prêt). En attente...")
                print("   Laissez cette fenêtre ouverte et lancez Microsoft Flight Simulator 2024 (ou attendez la fin de son chargement).")
            if tentative % 5 == 0:
                print(f"   [Diagnostic] Tentative {tentative} — erreur : {type(e).__name__}: {e}")
            time.sleep(5)


def calculer_distance_km(lat1, lon1, lat2, lon2):
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


# --- POSITIONS FICTIVES ET COMPTEUR DE DISTANCE DU VOL (v16) ---
def position_fantome(lat, lon, au_sol, ias, gs=None, moteur=True, agl=0.0, cap_rad=None):
    """True si la position est une position fictive du simulateur (menus, chargement, pause), memes regles que api_tracker.php :
    paquet vide 0 / 0, position 0 / 90 (ocean Indien), Boeing Field (KBFI) cap 120 a l'arret, avion « en l'air » a l'arret
    tres haut ou moteur coupe."""
    if abs(lat) <= 0.01 and abs(lon) <= 0.01:
        return True
    if abs(lat) <= 0.001 and abs(lon - 90) <= 0.001:
        return True
    gs_kbfi = ias if gs is None else gs
    if abs(lat - 47.518932) < 0.0005 and abs(lon + 122.294505) < 0.0005 and gs_kbfi < 1:
        if cap_rad is None or abs((math.degrees(cap_rad) + 360) % 360 - 120) < 2:
            return True
    gs_air = 0.0 if gs is None else gs
    if not au_sol and gs_air < 3 and ias < 5 and (agl > 3000 or not moteur):
        return True
    return False


class CompteurDistance:
    """Distance parcourue en vol (NM) pour le vol en cours. Ne compte que les paquets complets et les positions reelles ;
    refuse les sauts impossibles (plus de 3 NM a plus de 700 kt : teleportation, deplacement manuel) comme acm_trk_saut du
    serveur ; repart de zero a chaque nouveau vol : decollage apres au moins 2 min au sol, retour au parking ou vol charge
    depuis le menu (saut), autre appareil."""
    SAUT_NM = 3.0
    VITESSE_MAX_KT = 700.0
    SOL_MIN_S = 120

    def __init__(self):
        self.total_nm = 0.0
        self.dernier = None        # (lat, lon, t) de la derniere position valide
        self.sol_depuis = None     # debut de l'arret au sol en cours
        self.fantome_vu = False    # position fictive vue depuis la derniere position valide (menu / chargement)
        self.titre = ""
        self.sauts = 0
        self.remises_a_zero = 0

    def nouveau_vol(self):
        self.total_nm = 0.0
        self.remises_a_zero += 1

    def maj(self, t, lat, lon, au_sol, ias, gs=None, moteur=True, agl=0.0, cap_rad=None, incomplet=False, titre=""):
        if incomplet or lat is None or lon is None:
            return self.total_nm
        lat, lon, ias = float(lat), float(lon), float(ias or 0.0)
        gs = None if gs is None else float(gs)
        agl = float(agl or 0.0)
        if titre:
            if self.titre and titre != self.titre:
                # autre appareil charge : nouveau vol, la prochaine position sert de depart
                self.nouveau_vol()
                self.dernier = None
                self.sol_depuis = None
            self.titre = titre
        if position_fantome(lat, lon, au_sol, ias, gs, moteur, agl, cap_rad):
            self.fantome_vu = True
            return self.total_nm
        fantome_vu, self.fantome_vu = self.fantome_vu, False
        if self.dernier is None:
            self.dernier = (lat, lon, t)
            if au_sol and self.sol_depuis is None:
                self.sol_depuis = t
            return self.total_nm
        la, lo, t0 = self.dernier
        nm = calculer_distance_km(la, lo, lat, lon) * 0.539957
        dt = max(1.0, t - t0)
        self.dernier = (lat, lon, t)
        if nm > self.SAUT_NM and (nm / (dt / 3600.0) > self.VITESSE_MAX_KT or fantome_vu):
            # saut : rien n'est compte, la position repart d'ici. Pose au sol ou apres le menu = nouveau vol ;
            # deplacement manuel en vol = le vol continue sans ce trajet
            self.sauts += 1
            if au_sol or fantome_vu:
                self.nouveau_vol()
            self.sol_depuis = t if au_sol else None
            return self.total_nm
        if au_sol:
            if self.sol_depuis is None:
                self.sol_depuis = t
        else:
            if self.sol_depuis is not None and t - self.sol_depuis >= self.SOL_MIN_S:
                self.nouveau_vol()  # decollage apres au moins 2 min au sol : nouveau vol
            self.sol_depuis = None
            if ias > 40:
                self.total_nm += nm
        return self.total_nm


def get_exam_status():
    """Récupère le statut d'examen DGAC + points VAC via l'API distante (remplace l'ancien accès direct à la BDD)."""
    try:
        r = requests.get(f"{BASE_URL}/api_exam_status.php", params={'api_token': API_TOKEN}, timeout=5)
        d = r.json()
        if d.get('status') == 'success':
            return d
    except Exception:
        pass
    return {"exam_active": 0, "exam_arr": None, "vac_points": {}}


def envoyer_telemetrie_live(status_data):
    """Envoie la telemetrie en direct au serveur pour alimenter le panneau MSFS LIVE TRACKER
    de la page flight_plan.php (sinon la page ne recoit jamais rien pendant le vol)."""
    try:
        payload = dict(status_data)
        payload['api_token'] = API_TOKEN
        r = requests.post(f"{BASE_URL}/api_tracker.php", json=payload, timeout=5)
        return r.json() if r.ok else {}
    except Exception:
        return {}  # une perte de connexion ponctuelle ne doit pas interrompre le vol


# v13 : donnees de configuration pour l'analyse des vols (FDM) et le carnet de vol pro. Lecture rapide (chaque seconde) :
# volets, train, alarmes, altitude indiquee ; lente (toutes les 3 s) : feux, transpondeur, frein de parc, carburant, heure du
# simulateur. Une valeur que le simulateur ne donne pas n'est simplement pas envoyee (le site saute alors le controle).
FDM_RAPIDE = (("flaps_pct", "TRAILING_EDGE_FLAPS_LEFT_PERCENT"), ("gear_pct", "GEAR_TOTAL_PCT_EXTENDED"),
              ("flap_exc", "FLAP_SPEED_EXCEEDED"), ("ovspd", "OVERSPEED_WARNING"), ("stall", "STALL_WARNING"),
              ("ind_alt", "INDICATED_ALTITUDE"))
FDM_LENT = (("gear_retr", "IS_GEAR_RETRACTABLE"), ("lt_beacon", "LIGHT_BEACON"), ("lt_land", "LIGHT_LANDING"),
            ("lt_strobe", "LIGHT_STROBE"), ("lt_nav", "LIGHT_NAV"), ("lt_taxi", "LIGHT_TAXI"),
            ("brake_park", "BRAKE_PARKING_POSITION"), ("fuel_lbs", "FUEL_TOTAL_QUANTITY_WEIGHT"),
            ("ap", "AUTOPILOT_MASTER"), ("zulu_s", "ZULU_TIME"), ("seatbelt", "CABIN_SEATBELTS_ALERT_SWITCH"))
fdm_lent = {"t": 0.0, "valeurs": {}, "sim": None, "xpdr": None}


def lire_fdm(aq, sim, extra):
    for cle, simvar in FDM_RAPIDE:
        try:
            v = aq.get(simvar)
            if v is not None:
                extra[cle] = round(float(v), 3)
        except Exception:
            pass
    if time.time() - fdm_lent["t"] >= 3:
        fdm_lent["t"] = time.time()
        vals = {}
        for cle, simvar in FDM_LENT:
            try:
                v = aq.get(simvar)
                if v is not None:
                    vals[cle] = round(float(v), 3)
            except Exception:
                pass
        # TRANSPONDER STATE (0 arret, 1 attente, 2 test, 3 marche, 4 ALT) n'est pas dans la liste de la bibliotheque : requete declaree ici
        try:
            if fdm_lent["sim"] is not sim:
                from SimConnect.RequestList import Request
                fdm_lent["xpdr"] = Request((b'TRANSPONDER STATE:1', b'Enum'), sim, _time=50)
                fdm_lent["sim"] = sim
            v = fdm_lent["xpdr"].value
            if v is not None:
                vals["xpdr"] = int(v)
        except Exception:
            pass
        # v33 (09/12/2026) : DATE du simulateur (le pilote peut voler le 20 juillet un 9 decembre) : jour de l'annee et annee UTC,
        # envoyes au site (vie au sol de la bonne saison tout de suite) et gardes pour les decors de saison (paquet du mois du
        # simulateur pose au prochain arret du simulateur, acm_secteurs v33).
        try:
            if fdm_lent.get("sim_date") is not sim:
                from SimConnect.RequestList import Request
                fdm_lent["jour_req"] = Request((b'ZULU DAY OF YEAR', b'Number'), sim, _time=50)
                fdm_lent["an_req"] = Request((b'ZULU YEAR', b'Number'), sim, _time=50)
                fdm_lent["sim_date"] = sim
            j, a = fdm_lent["jour_req"].value, fdm_lent["an_req"].value
            if j is not None and a is not None and 1 <= int(j) <= 366 and 1900 <= int(a) <= 2200:
                vals["zulu_jour_an"] = int(j); vals["zulu_an"] = int(a)
                noter_date_simulateur(int(a), int(j))
        except Exception:
            pass
        fdm_lent["valeurs"] = vals
    extra.update(fdm_lent["valeurs"])


FICHIER_DATE_SIM = "date_simulateur.json"     # v33 : lu par acm_secteurs (saison des decors)
_date_sim_ecrite = {"cle": None, "t": 0.0}


def noter_date_simulateur(an, jour_an):
    """v33 : garde la date du simulateur (annee, jour de l'annee, mois) dans le dossier du traqueur, au plus toutes les 5 min."""
    import datetime
    try:
        d = datetime.date(an, 1, 1) + datetime.timedelta(days=jour_an - 1)
        if jour_an < 1 or d.year != an:
            return
        mois = d.month
    except Exception:
        return
    cle = (an, mois)
    if cle == _date_sim_ecrite["cle"] and time.time() - _date_sim_ecrite["t"] < 300:
        return
    try:
        f = os.path.join(DOSSIER_TRAQUEUR, FICHIER_DATE_SIM)
        with open(f + ".tmp", "w", encoding="utf-8") as fo:
            json.dump({"an": an, "jour_an": jour_an, "mois": mois, "vu": time.time()}, fo)
        os.replace(f + ".tmp", f)
        _date_sim_ecrite.update(cle=cle, t=time.time())
    except Exception:
        pass


# v14 : voix dynamiques du site (cles dyn_<pilote>_<empreinte>). AcmPilotage ne joue un ordre radio qu'une fois et ignore un
# fichier absent : l'ordre ne lui est transmis qu'une fois le WAV telecharge (le site le repropose pendant 5 min).
voix_echecs = {}


def voix_dynamiques(ambiance):
    ordres = ambiance.get('ordres') if isinstance(ambiance, dict) else None
    if not isinstance(ordres, list):
        return ambiance
    dossier = os.path.join(DOSSIER_SOL, 'radio')
    os.makedirs(dossier, exist_ok=True)
    gardes, telecharges = [], 0
    for o in ordres:
        cle = str(o.get('nature', '')) if isinstance(o, dict) else ''
        if not (isinstance(o, dict) and o.get('url') and re.match(r'^dyn_\d+_[a-f0-9]{12}$', cle)):
            gardes.append(o)
            continue
        cible = os.path.join(dossier, cle + '.wav')
        if not os.path.isfile(cible) and telecharges < 2 and time.time() >= voix_echecs.get(cle, 0):
            telecharges += 1
            try:
                r = requests.get(f"{BASE_URL}/{o['url']}", params={'api_token': API_TOKEN}, timeout=8)
                if r.ok and r.content[:4] == b'RIFF' and len(r.content) > 1000:
                    with open(cible + '.tmp', 'wb') as f:
                        f.write(r.content)
                    os.replace(cible + '.tmp', cible)
                else:
                    voix_echecs[cle] = time.time() + 3
            except Exception:
                voix_echecs[cle] = time.time() + 5
        if os.path.isfile(cible):
            gardes.append(o)
    ambiance = dict(ambiance)
    ambiance['ordres'] = gardes
    return ambiance


def nettoyer_voix_dynamiques():
    try:
        dossier = os.path.join(DOSSIER_SOL, 'radio')
        for nom in os.listdir(dossier):
            chemin = os.path.join(dossier, nom)
            if nom.startswith('dyn_') and time.time() - os.path.getmtime(chemin) > 2 * 86400:
                os.remove(chemin)
    except Exception:
        pass


nettoyer_voix_dynamiques()
print("=" * 60)
print("⚖️ Traqueur MSFS & Juge de Paix Démarrés...")
print("=" * 60)

sim, aq = connecter_simconnect()

# v18 : plan de vol envoye depuis la valise du site, charge par SimConnect avion arrete au sol (acm_plan_sim.py)
import acm_plan_sim
plan_simulateur = acm_plan_sim.PlanSimulateur(requests, BASE_URL, API_TOKEN, DOSSIER_TRAQUEUR,
                                              lambda chemin: acm_plan_sim.chargeur_simconnect(sim)(chemin),
                                              journal=journal, config=charger_config, sauver=sauver_config)

# --- VARIABLES GLOBALES DE SUIVI ---
points_valides = set()
total_distance_nm = 0.0
compteur_distance = CompteurDistance()
etat_precedent_sol = 1
derniere_vitesse_verticale = 0.0
derniere_agl = 0.0           # hauteur sol du dernier paquet complet
derniere_pos = None          # position du dernier paquet complet (detection du retour au parking)
exam_status = get_exam_status()
dernier_check_exam = time.time()
titre_avion = ""
dernier_check_titre = 0.0
effets_mission = EffetsMission()
services_sol = ServicesSol()
pannes_reelles = PannesReelles()
# v20 : carburant reel des missions (reservoirs regles au depart, ravitaillement en vol), consignes du site (acm_carburant.py)
# v26 : reservoirs refuses par l'appareil detectes et ecartes, quantite reellement recue mesuree et envoyee au site
# v27 : quantite reellement recue mesuree sur FUEL TOTAL QUANTITY (reservoir cache de l'EF2000 compris : plus de livraison de trop)
import acm_carburant
import acm_annonce   # v28 : annonce des mises a jour du site (fenetre du traqueur)
carburant_missions = acm_carburant.Carburant(DOSSIER_TRAQUEUR, journal=print)
pilotage = Pilotage()
# v30 (05/11/2026) : AeroClubManager Panneaux (AcmPanneaux.exe, services au sol 2.0.8) lance automatiquement pendant que le
# simulateur tourne, seulement si un des trois panneaux USB est branche, jamais en double, jamais avec le logiciel d'origine
# des panneaux ; reglage « panneaux_auto » de config.json (true par defaut, false pour ne jamais le lancer)
import acm_panneaux
try:
    _cfg_pan = charger_config()
    if acm_panneaux.CLE_CONFIG not in _cfg_pan:
        _cfg_pan[acm_panneaux.CLE_CONFIG] = True   # ecrit une fois pour que le reglage soit visible dans config.json
        sauver_config(_cfg_pan)
except Exception:
    pass
lanceur_panneaux = acm_panneaux.LanceurPanneaux(DOSSIER_SOL, charger_config, journal)
# v41 (02/01/2027) : les panneaux sont verifies dans un fil a part (ils ont retenu la boucle trois minutes, decollage et atterrissage
# perdus) ; le temoin ecrit au journal le nom de l'etape si la boucle attend plus de 20 s
panneaux_a_part = acm_panneaux.PanneauxAPart(lanceur_panneaux)
temoin = acm_robustesse.TemoinBoucle(journal=journal)
# v39 (30/12/2026) : « Je retrouve mon avion comme je l'ai laissé » et « Refaire mon approche » (AcmAvion.exe, services au sol)
import acm_etat_avion
import acm_approche


def _envoyer_entrainement(corps):
    r = requests.post(f"{BASE_URL}/api_entrainement.php", json=dict(corps, api_token=API_TOKEN), timeout=5)
    return r.json() if r.ok else {}


etat_avion = acm_etat_avion.EtatAvion(DOSSIER_TRAQUEUR, DOSSIER_SOL, journal)
entrainement = acm_approche.Entrainement(DOSSIER_TRAQUEUR, DOSSIER_SOL, _envoyer_entrainement, journal)

try:
    while True:
        try:
            temoin.etape("vérifications et mises à jour")   # v41
            # v25 : fichiers indispensables effaces (nettoyage de TEMP...) -> message et redemarrage ; verifie toutes les 15 s
            SURVEILLANCE.verifier()
            # v23 : touche C dans cette fenetre -> commandes de tir (touches et boutons de manette)
            touche_console_commandes()
            # v21 : mises a jour mises de cote (tablette, effets, personnages...) : installees des que le simulateur est ferme
            if MAJ_EN_ATTENTE:
                try:
                    installer_maj_en_attente()
                except Exception:
                    pass

            # Le statut d'examen n'est rafraîchi que toutes les 10s (pas besoin de plus, évite de spammer le serveur)
            if time.time() - dernier_check_exam >= 10:
                temoin.etape("site : examen en cours")
                exam_status = get_exam_status()
                dernier_check_exam = time.time()

            temoin.etape("simulateur : position de l'avion")
            # Nom de l'appareil (aircraft.cfg) : permet a la tablette EFB de choisir la bonne checklist
            if time.time() - dernier_check_titre >= 10:
                dernier_check_titre = time.time()
                try:
                    t = aq.get("TITLE")
                    if isinstance(t, bytes):
                        t = t.decode("utf-8", "ignore")
                    titre_lu = (t or "").replace("\x00", "").strip()
                    if titre_lu:   # v28 (02/11/2026) : un nom lu vide quelques secondes (transport AcmSaut) n'est pas un changement d'appareil
                        titre_avion = titre_lu
                except Exception:
                    pass

            try:
                lat_b = aq.get("PLANE_LATITUDE")
                lon_b = aq.get("PLANE_LONGITUDE")
                alt_b = aq.get("PLANE_ALTITUDE")
                agl_b = aq.get("PLANE_ALT_ABOVE_GROUND")
                lat = lat_b or 0.0
                lon = lon_b or 0.0
                alt = alt_b or 0.0
                agl = agl_b or 0.0
                speed = aq.get("AIRSPEED_INDICATED") or 0.0
                vertical_speed = aq.get("VERTICAL_SPEED") or 0.0
                # Attention : "x or 1" transformerait un 0 legitime (en vol / moteur coupe) en 1
                sog = aq.get("SIM_ON_GROUND")
                # Le simulateur renvoie parfois des valeurs vides (None) pendant quelques secondes : un tel paquet ne compte
                # ni comme un atterrissage ni comme une position (il n'est pas envoye au site)
                paquet_incomplet = None in (lat_b, lon_b, alt_b, agl_b, sog)
                sim_on_ground = int(sog) if sog is not None else etat_precedent_sol
                eng = aq.get("GENERAL_ENG_COMBUSTION:1")
                engine_on = int(eng) if eng is not None else 1
                g_force = aq.get("G_FORCE") or 1.0
                fuel_qty = aq.get("FUEL_TOTAL_QUANTITY") or 0.0
                fuel_cap = aq.get("FUEL_TOTAL_CAPACITY") or 1.0
                fuel_percent = (fuel_qty / fuel_cap) * 100 if fuel_cap > 0 else 100.0
                # v26 : consommation des moteurs (carburant reellement recu au ravitaillement en vol, acm_carburant.py)
                if not paquet_incomplet:
                    carburant_missions.observer(fuel_qty)
            except Exception:
                # MSFS a probablement été fermé ou n'a pas encore terminé de charger : on retente une connexion propre
                print("⚠️ Connexion à MSFS perdue ou non prête. Nouvelle tentative...")
                effets_mission.reinitialiser()
                pilotage.reinitialiser()
                panneaux_a_part.pause(); temoin.etape(None)   # v41 : attente normale du simulateur
                sim, aq = connecter_simconnect()
                continue

            # v30 : panneaux USB branches -> AeroClubManager Panneaux (verifie toutes les 5 s, une ligne au journal par changement)
            # v41 : dans un fil a part ; ici on signale seulement que le simulateur repond
            try:
                panneaux_a_part.vu()
            except Exception:
                pass
            temoin.etape("simulateur : données de vol")

            # Donnees des missions speciales : ecopage (sur l'eau), largage (chute de masse), vent pour la precision
            extra = {}
            for cle_srv, simvar in (("ground_speed", "GROUND_VELOCITY"), ("heading_rad", "PLANE_HEADING_DEGREES_TRUE"),
                                    ("total_weight_lbs", "TOTAL_WEIGHT"), ("surface_type", "SURFACE_TYPE"),
                                    ("wind_dir", "AMBIENT_WIND_DIRECTION"), ("wind_kt", "AMBIENT_WIND_VELOCITY")):
                try:
                    v = aq.get(simvar)
                    if v is not None:
                        extra[cle_srv] = v
                except Exception:
                    pass

            try:
                b = aq.get("PLANE_BANK_DEGREES")
                p = aq.get("PLANE_PITCH_DEGREES")
                if b is not None:
                    extra['bank_deg'] = round(math.degrees(b), 1)
                if p is not None:
                    extra['pitch_deg'] = round(-math.degrees(p), 1)
            except Exception:
                pass
            try:
                lire_fdm(aq, sim, extra)
            except Exception:
                pass

            # Feux et fumigenes de la mission en cours (pas de lat/lon valide dans les menus du jeu)
            if abs(lat) > 0.01 and not paquet_incomplet:
                temoin.etape("site : effets, objets et services de la mission")
                try:
                    effets_mission.mettre_a_jour()
                except Exception:
                    effets_mission.reinitialiser()
                # Objets animes des missions speciales (planeur, banderole, ailiers, avion suspect)
                try:
                    pilotage.maj()
                except Exception:
                    pass
                # Services au sol (vehicule + passagers) au depart de la mission
                try:
                    services_sol.maj(lat, lon, sim_on_ground == 1, float(extra.get('ground_speed', speed) or 0))
                except Exception:
                    pass

            # v39 : « Refaire mon approche » : pendant l'entraînement la boucle s'arrête ici. Le site ne reçoit ni télémétrie (heures,
            # usure, pannes, missions), ni atterrissage, ni accident ; les compteurs repartent de la position du moment.
            contexte = None
            temoin.etape("entraînement et atterrissage")
            try:
                cap_v39 = extra.get('heading_rad')
                contexte = {"t": time.time(), "lat": lat, "lon": lon, "alt": alt, "agl": agl, "au_sol": sim_on_ground == 1, "ias": speed, "vs": vertical_speed,
                            "cap": (math.degrees(cap_v39) + 360) % 360 if cap_v39 is not None else None, "gs": float(extra.get('ground_speed', speed) or 0),
                            "moteur": engine_on != 0, "titre": titre_avion, "examen": exam_status.get('exam_active') == 1,
                            "fictif": paquet_incomplet or position_fantome(lat, lon, sim_on_ground == 1, speed, extra.get('ground_speed'), engine_on != 0, agl, cap_v39)}
                contexte["brut"] = dict(extra, latitude=lat, longitude=lon, altitude=alt, agl=agl, speed=speed, vertical_speed=vertical_speed, g_force=g_force,
                                        fuel_percent=fuel_percent, on_ground=sim_on_ground, engine_on=engine_on, aircraft_model=titre_avion)
                if entrainement.tour(contexte, accident.vu if entrainement.actif else False):
                    etat_avion.voler(contexte)
                    accident.vu = False
                    etat_precedent_sol, derniere_vitesse_verticale, derniere_agl = sim_on_ground, 0.0, agl
                    if not contexte["fictif"]:
                        derniere_pos = (lat, lon)
                    compteur_distance.dernier = None
                    time.sleep(1)
                    continue
            except Exception as e:
                journal(f"⚠️ Entraînement : {e}")

            # =========================================================
            # ⚖️ LE JUGE DE PAIX : DÉTECTION DU TOUCHDOWN
            # =========================================================
            # Retour au parking / nouveau vol : l'avion "saute" de plusieurs km, ce n'est pas un atterrissage
            teleporte = derniere_pos is not None and calculer_distance_km(derniere_pos[0], derniere_pos[1], lat, lon) > 3
            if paquet_incomplet:
                sim_on_ground = etat_precedent_sol
            elif etat_precedent_sol == 0 and sim_on_ground == 1 and (teleporte or derniere_agl > 300):
                print("ℹ️ Avion replacé au sol (retour au parking ou nouveau vol) : ce n'est pas un atterrissage, rien n'est compté.")
            elif etat_precedent_sol == 0 and sim_on_ground == 1:
                fpm = int(derniere_vitesse_verticale)
                print(f"\n🛬 TOUCHDOWN DÉTECTÉ ! Impact à {fpm} FPM")

                try:
                    reponse = requests.post(f"{BASE_URL}/api_landing.php", data={
                        'api_token': API_TOKEN, 'fpm': fpm, 'lat': lat, 'lon': lon
                    }, timeout=10)
                    print(f"👨‍⚖️ Verdict du Juge : {reponse.json().get('message', 'Envoyé')}")
                except Exception as e:
                    print(f"❌ Erreur de communication avec le serveur web : {e}")
                    SURVEILLANCE.verifier(force=True)   # v25 : fichiers effaces ? redemarrage tout de suite

            etat_precedent_sol = sim_on_ground
            if not paquet_incomplet:
                derniere_vitesse_verticale = vertical_speed
                derniere_agl = agl
                if abs(lat) > 0.01:
                    derniere_pos = (lat, lon)
            # =========================================================

            on_ground = sim_on_ground
            # v34 : accident annonce par le simulateur (apres le juge de paix : le site remplace un toucher deja compte)
            if not paquet_incomplet:
                accident.noter(lat, lon, vertical_speed, g_force, agl, float(extra.get('ground_speed', speed) or 0), sim_on_ground == 1, titre_avion)
            accident.maj()

            # Position fictive du simulateur (menus, chargement) ou paquet incomplet : ni point VAC ni distance
            try:
                position_fictive = paquet_incomplet or position_fantome(lat, lon, on_ground == 1, speed, extra.get('ground_speed'),
                                                                        engine_on != 0, agl, extra.get('heading_rad'))
            except Exception:
                position_fictive = paquet_incomplet

            # v18 : plan de vol de la valise (jamais sur une position fictive ni un paquet incomplet)
            try:
                plan_simulateur.maj(on_ground == 1, float(extra.get('ground_speed', speed) or 0.0), position_fictive)
            except Exception:
                pass

            # Validation des points VAC (si examen actif)
            message_vac = None
            if exam_status.get('exam_active') == 1 and exam_status.get('vac_points') and not position_fictive:
                for nom_point, donnees in exam_status['vac_points'].items():
                    if nom_point in points_valides:
                        continue
                    dist = calculer_distance_km(lat, lon, donnees['lat'], donnees['lon'])
                    if dist <= donnees['rayon_tolerance_km']:
                        points_valides.add(nom_point)
                        message_vac = f"✅ Point {nom_point} validé !"
                        break

            # Calcul de distance (v16) : paquets incomplets, positions fictives et sauts ignores, remise a zero a chaque nouveau vol
            try:
                total_distance_nm = compteur_distance.maj(time.time(), lat, lon, on_ground == 1, speed, gs=extra.get('ground_speed'),
                                                          moteur=engine_on != 0, agl=agl, cap_rad=extra.get('heading_rad'),
                                                          incomplet=paquet_incomplet, titre=titre_avion)
            except Exception:
                pass

            # Statut complet (envoye au serveur en direct + garde une copie locale)
            status_data = {
                "timestamp": int(time.time()), "latitude": lat, "longitude": lon, "altitude": alt,
                "agl": agl, "speed": speed, "vertical_speed": vertical_speed, "g_force": g_force,
                "flown_distance": total_distance_nm,
                "fuel_percent": fuel_percent, "on_ground": on_ground, "engine_on": engine_on,
                "vac_message": message_vac, "exam_active": 1 if exam_status.get('exam_active') == 1 else 0,
                "aircraft_model": titre_avion
            }
            status_data.update(extra)
            # v26 : capacite des seuls reservoirs qui acceptent le carburant, carburant reellement recu du ravitailleur (mesure)
            if not paquet_incomplet:
                try:
                    carburant_missions.titre = titre_avion
                    carburant_missions.mesurer(aq.get, on_ground == 1)
                    status_data.update(carburant_missions.telemetrie())
                except Exception:
                    pass

            status_data.update(etat_avion.telemetrie()); status_data.update(entrainement.telemetrie())   # v39
            temoin.etape("site : envoi de la position")
            reponse_serveur = None if paquet_incomplet else envoyer_telemetrie_live(status_data)
            temoin.etape("réponse du site")
            pannes_reelles.appliquer(sim, (reponse_serveur or {}).get('pannes'))
            acm_annonce.afficher_annonce((reponse_serveur or {}).get('annonce'))   # v28 : une fois par etape, jamais bloquant
            # v39 : état de l'avion rangé (noté, puis remis au chargement suivant) ; demande « Refaire mon approche »
            if contexte and (reponse_serveur or contexte["fictif"]):
                r39 = reponse_serveur or {}
                contexte["occupe"] = bool((r39.get('carburant') or {}).get('regler')) or contexte["examen"]
                etat_avion.maj(contexte, r39.get('etat_avion'))
                try:
                    entrainement.consigne(r39.get('entrainement'), contexte,
                                          lambda: {n.replace('_', ' '): round(q, 3) for n, q, _ in carburant_missions.reservoirs(aq.get)})
                except Exception as e:
                    journal(f"⚠️ Entraînement : {e}")
            # v20 : carburant des missions (jamais sur un paquet incomplet ou une position fictive)
            if reponse_serveur and not position_fictive:
                try:
                    carburant_missions.appliquer(aq.get, aq.set, reponse_serveur.get('carburant'), on_ground == 1)
                except Exception:
                    pass
            # Demandes du pilote et evenements (camion-citerne, mecano, saut...) : deposes pour AcmPilotage, qui les lit
            # toutes les demi-secondes (reponse en 1 a 2 s au lieu d'attendre qu'il interroge lui-meme le site)
            ambiance = (reponse_serveur or {}).get('ambiance')
            if ambiance is not None and os.path.isdir(DOSSIER_SOL):
                try:
                    ambiance = voix_dynamiques(ambiance)
                except Exception:
                    pass
                try:
                    tmp_ordres = os.path.join(DOSSIER_SOL, 'ordres.json.tmp')
                    with open(tmp_ordres, 'w', encoding='utf-8') as f:
                        json.dump(ambiance, f)
                    os.replace(tmp_ordres, os.path.join(DOSSIER_SOL, 'ordres.json'))
                except Exception:
                    pass

            json_path = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), 'live_status.json')
            with open(json_path, 'w', encoding='utf-8') as f:
                json.dump(status_data, f)

        except Exception:
            pass

        temoin.etape(None)
        time.sleep(1)  # 1 seconde pour une bonne précision du touchdown

except KeyboardInterrupt:
    effets_mission.fermer()
    print("\n🛑 Arrêt du Traqueur.")
