# -*- coding: utf-8 -*-
"""v38 : python installateur/prefixe_exe.py dist/traqueur.exe
Jusqu'a la v37, la mise a jour relancait le nouveau traqueur.exe avec les variables _PYI_* de l'ancien : il refusait de demarrer
(« Security validation failure »). Le lanceur du nouvel exe lit donc des variables d'un autre nom (_PYJ_*) et ignore celles de l'ancien.
Seul le programme de lancement (avant l'archive) est touche ; meme longueur, donc rien ne bouge."""
import struct
import sys


def fin_du_programme(b):
    pe = struct.unpack_from("<I", b, 0x3C)[0]
    assert b[:2] == b"MZ" and b[pe:pe + 4] == b"PE\0\0", "pas un programme Windows"
    n, opt = struct.unpack_from("<H", b, pe + 6)[0], struct.unpack_from("<H", b, pe + 20)[0]
    return max(sum(struct.unpack_from("<II", b, pe + 24 + opt + 40 * i + 16)) for i in range(n))


def changer(b):
    fin = fin_du_programme(b)
    tete = b[:fin]
    if b"_PYJ_" in tete and b"_PYI_" not in tete:
        return b
    for nom in (b"_PYI_ARCHIVE_FILE\0", b"_PYI_APPLICATION_HOME_DIR\0", b"_PYI_PARENT_PROCESS_LEVEL\0"):
        assert nom in tete, "lanceur PyInstaller inconnu : %r absent" % nom
    return tete.replace(b"_PYI_", b"_PYJ_") + b[fin:]


if __name__ == "__main__":
    with open(sys.argv[1], "rb") as f:
        avant = f.read()
    apres = changer(avant)
    assert len(apres) == len(avant)
    with open(sys.argv[1], "wb") as f:
        f.write(apres)
    print("lanceur prepare :", sys.argv[1], len(apres), "octets")
