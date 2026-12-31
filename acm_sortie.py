# -*- coding: utf-8 -*-
"""v40 (31/12/2026) : nos programmes ne retiennent plus jamais le simulateur.

Message d'un pilote : « le acm veilleur m'empeche de redemarrer le simu sur 2020 ou 2024, je dois faire ctrl+alt+sup et fin de tache ».
Cause : quand le simulateur lance lui-meme le traqueur (exe.xml), tout ce que le traqueur ouvre a son tour compte, pour Windows
(version Store : meme paquet) comme pour Steam (meme famille de programmes), comme une partie du simulateur. Le traqueur reste
ouvert apres le vol et le veilleur ne s'arrete jamais : le jeu est « deja en cours d'execution ».

Remede : lance par le simulateur, le traqueur demande a l'explorateur de Windows de l'ouvrir a sa place, attend que cette nouvelle
fenetre ait pris le verrou, puis se ferme. Mesure le 31/12 depuis une vraie application du Store : un programme lance normalement
garde le paquet de l'application, lance par l'explorateur il ne l'a plus. Si la sortie rate, le traqueur continue comme avant (les
vols d'abord), sans ouvrir le veilleur, et dit de fermer sa fenetre avant de relancer le simulateur.
"""
import os
import re
import sys
import time

PROCESSUS_SIM = ("flightsimulator2024.exe", "flightsimulator.exe")
PAQUETS_SIM = re.compile(r"^Microsoft\.(Limitless|FlightSimulator)_", re.I)
ATTENTE_VERROU_LIBRE_S = 25.0    # apres une mise a jour, l'ancien traqueur surveille le nouveau 5 s, puis rend le verrou
ATTENTE_NOUVEAU_S = 45.0         # le nouveau se decompresse puis prend le verrou (2 a 5 s d'ordinaire)
GENERATIONS_MAX = 12


# ------------------------------------------------------------------ Windows
def paquet_courant():
    """Nom complet du paquet Store auquel appartient ce programme, '' s'il n'appartient a aucun."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        n = ctypes.c_uint32(512)
        tampon = ctypes.create_unicode_buffer(512)
        return tampon.value if ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), tampon) == 0 else ""
    except Exception:
        return ""


def table_processus():
    """{pid: (nom en minuscules, pid du parent)}"""
    import ctypes
    from ctypes import wintypes

    class ENTREE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ENTREE)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.CreateToolhelp32Snapshot(0x2, 0)
    t = {}
    if not h or h == wintypes.HANDLE(-1).value:
        return t
    try:
        e = ENTREE()
        e.dwSize = ctypes.sizeof(ENTREE)
        ok = k.Process32FirstW(h, ctypes.byref(e))
        while ok:
            t[e.th32ProcessID] = (e.szExeFile.lower(), e.th32ParentProcessID)
            ok = k.Process32NextW(h, ctypes.byref(e))
    finally:
        k.CloseHandle(h)
    return t


def naissance(pid):
    """Heure de creation du processus (nombre de Windows), None si inconnue."""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return None
        try:
            f = [wintypes.FILETIME() for _ in range(4)]
            if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in f]):
                return None
            return (f[0].dwHighDateTime << 32) | f[0].dwLowDateTime
        finally:
            k.CloseHandle(h)
    except Exception:
        return None


# ------------------------------------------------------------------ suis-je dans le simulateur ?
def ancetre_sim(pid, table, nee=naissance, noms=PROCESSUS_SIM):
    """Nom du simulateur s'il est le parent, le grand-parent... de pid, sinon None. Windows redonne les numeros des programmes
    fermes : un « parent » ne apres son enfant n'est pas son parent."""
    vus = set()
    for _ in range(GENERATIONS_MAX):
        if pid not in table or pid in vus:
            return None
        vus.add(pid)
        parent = table[pid][1]
        if not parent or parent not in table:
            return None
        a, b = nee(parent), nee(pid)
        if a is not None and b is not None and a > b:
            return None
        if table[parent][0] in noms:
            return table[parent][0]
        pid = parent
    return None


def dans_le_simulateur(paquet=paquet_courant, table=table_processus, nee=naissance, pid=None, noms=PROCESSUS_SIM):
    """Raison (texte) si ce programme compte comme une partie du simulateur, '' sinon."""
    try:
        p = paquet() or ""
        if PAQUETS_SIM.match(p):
            return "paquet " + p.split("_")[0]
    except Exception:
        pass
    try:
        a = ancetre_sim(os.getpid() if pid is None else pid, table(), nee, noms)
        if a:
            return "ouvert par " + a
    except Exception:
        pass
    return ""


# ------------------------------------------------------------------ la sortie
def vient_d_internet(exe):
    """True si Windows a marque ce fichier « telecharge » (zip ouvert a la main) : l'explorateur afficherait son avertissement
    par-dessus le simulateur a chaque vol. Installe ou mis a jour tout seul, le traqueur n'a pas cette marque."""
    try:
        with open(os.path.abspath(exe) + ":Zone.Identifier", "rb") as f:
            return re.search(rb"ZoneId\s*=\s*[34]", f.read(4096)) is not None
    except OSError:
        return False


def ouvrir_par_explorateur(exe):
    import subprocess
    explorateur = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "explorer.exe")
    subprocess.Popen([explorateur, os.path.abspath(exe)], close_fds=True)


def sortir(exe, verrou_pris, relance=False, raison=None, ouvrir=ouvrir_par_explorateur, journal=print,
           horloge=time.monotonic, dormir=time.sleep, marque=vient_d_internet):
    """Renvoie "dehors" (rien a faire), "sorti" (le nouveau traqueur tourne : se fermer), "deja" (un traqueur est deja ouvert)
    ou "reste" (sortie impossible : continuer ici). verrou_pris() -> bool : un traqueur tient-il le verrou ?"""
    raison = dans_le_simulateur() if raison is None else raison
    if not raison:
        return "dehors"
    if marque(exe):
        return "deja" if not relance and verrou_pris() else "reste"
    if relance:                                  # mise a jour : attendre que l'ancien ait fini de nous surveiller
        fin = horloge() + ATTENTE_VERROU_LIBRE_S
        while verrou_pris():
            if horloge() >= fin:
                return "reste"
            dormir(0.25)
    elif verrou_pris():
        return "deja"
    journal("🔓 Le traqueur s'ouvre dans sa propre fenêtre, pour ne pas gêner la prochaine ouverture du simulateur...")
    try:
        ouvrir(exe)
    except Exception as e:
        journal(f"⚠️ Ouverture séparée impossible ({e}). Le traqueur continue ici.")
        return "reste"
    fin = horloge() + ATTENTE_NOUVEAU_S
    while horloge() < fin:
        if verrou_pris():
            return "sorti"
        dormir(0.25)
    journal("⚠️ La nouvelle fenêtre ne s'est pas ouverte. Le traqueur continue ici.")
    return "reste"
