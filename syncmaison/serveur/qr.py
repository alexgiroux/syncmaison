"""Petit encodeur de codes QR (sans module externe), repris de la Console Pi."""
from __future__ import annotations

_QR_BLOCS_M = {  # version : (codes de correction par bloc, [(nb de blocs, octets de données par bloc), …])
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)])}
_QR_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38],
             8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _rs_reste(donnees: list[int], n: int) -> list[int]:
    gen = [1]
    for i in range(n):
        nouveau = [0] * (len(gen) + 1)
        for j, g in enumerate(gen):
            nouveau[j] ^= g
            nouveau[j + 1] ^= _GF_EXP[_GF_LOG[g] + i] if g else 0
        gen = nouveau
    reste = list(donnees) + [0] * n
    for i in range(len(donnees)):
        f = reste[i]
        if f:
            for j in range(1, len(gen)):
                if gen[j]:
                    reste[i + j] ^= _GF_EXP[_GF_LOG[gen[j]] + _GF_LOG[f]]
    return reste[len(donnees):]


def _bch(valeur: int, poly: int, decalage: int) -> int:
    r = valeur << decalage
    longueur = poly.bit_length()
    while r.bit_length() >= longueur:
        r ^= poly << (r.bit_length() - longueur)
    return (valeur << decalage) | r


def qr_matrice(texte: str, masque: int | None = None) -> list[list[bool]]:
    octets = texte.encode("utf-8")
    for version in range(1, 11):
        ec, groupes = _QR_BLOCS_M[version]
        capacite = sum(n * d for n, d in groupes)
        bits_long = 8 if version < 10 else 16
        if 4 + bits_long + 8 * len(octets) <= capacite * 8:
            break
    else:
        raise ValueError("texte trop long pour le code QR")
    # Données : mode octets (0100), longueur, octets, fin, remplissage
    bits = [0, 1, 0, 0] + [(len(octets) >> i) & 1 for i in range(bits_long - 1, -1, -1)]
    for o in octets:
        bits += [(o >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, capacite * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    donnees = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    i = 0
    while len(donnees) < capacite:
        donnees.append((0xEC, 0x11)[i % 2])
        i += 1
    blocs, pos = [], 0
    for n, d in groupes:
        for _ in range(n):
            blocs.append(donnees[pos:pos + d])
            pos += d
    corrections = [_rs_reste(b, ec) for b in blocs]
    final = []
    for i in range(max(len(b) for b in blocs)):
        final += [b[i] for b in blocs if i < len(b)]
    for i in range(ec):
        final += [c[i] for c in corrections]
    flux = [(o >> i) & 1 for o in final for i in range(7, -1, -1)] + [0] * (7 if 2 <= version <= 6 else 0)

    taille = 17 + 4 * version
    m = [[False] * taille for _ in range(taille)]
    reserve = [[False] * taille for _ in range(taille)]

    def poser(r, c, v):
        m[r][c] = bool(v)
        reserve[r][c] = True

    for (r0, c0) in ((0, 0), (0, taille - 7), (taille - 7, 0)):  # repères de position
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if 0 <= rr < taille and 0 <= cc < taille:
                    dedans = 0 <= r <= 6 and 0 <= c <= 6
                    poser(rr, cc, dedans and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4)))
    al = _QR_ALIGN[version]
    for r in al:
        for c in al:
            if reserve[r][c]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    poser(r + dr, c + dc, max(abs(dr), abs(dc)) != 1)
    for i in range(8, taille - 8):  # lignes de synchronisation
        poser(6, i, i % 2 == 0)
        poser(i, 6, i % 2 == 0)
    poser(taille - 8, 8, 1)  # module sombre
    for i in range(9):  # zones du format (remplies plus bas)
        if not reserve[8][i]:
            reserve[8][i] = True
        if not reserve[i][8]:
            reserve[i][8] = True
    for i in range(8):
        reserve[8][taille - 1 - i] = True
        reserve[taille - 1 - i][8] = True
    if version >= 7:
        info = _bch(version, 0x1F25, 12)
        for i in range(18):
            b = (info >> i) & 1
            poser(taille - 11 + i % 3, i // 3, b)
            poser(i // 3, taille - 11 + i % 3, b)

    # Placement en zigzag
    k = 0
    c = taille - 1
    vers_haut = True
    while c > 0:
        if c == 6:
            c -= 1
        lignes = range(taille - 1, -1, -1) if vers_haut else range(taille)
        for r in lignes:
            for cc in (c, c - 1):
                if not reserve[r][cc]:
                    m[r][cc] = bool(flux[k]) if k < len(flux) else False
                    k += 1
        vers_haut = not vers_haut
        c -= 2

    masques = [lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0,
               lambda r, c: (r + c) % 3 == 0, lambda r, c: (r // 2 + c // 3) % 2 == 0,
               lambda r, c: (r * c) % 2 + (r * c) % 3 == 0, lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
               lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0]

    def avec_masque(n):
        g = [ligne[:] for ligne in m]
        for r in range(taille):
            for cc in range(taille):
                if not reserve[r][cc] and masques[n](r, cc):
                    g[r][cc] = not g[r][cc]
        fmt = _bch((0b00 << 3) | n, 0x537, 10) ^ 0x5412  # correction M = 00
        b = [(fmt >> i) & 1 for i in range(15)]
        for i in range(6):
            g[i][8] = b[i]
        g[7][8], g[8][8], g[8][7] = b[6], b[7], b[8]
        for i in range(9, 15):
            g[8][14 - i] = b[i]
        for i in range(8):
            g[8][taille - 1 - i] = b[i]
        for i in range(8, 15):
            g[taille - 15 + i][8] = b[i]
        return [[bool(x) for x in ligne] for ligne in g]

    def penalite(g):
        p = 0
        for lignes in (g, [list(x) for x in zip(*g)]):
            for ligne in lignes:
                serie, prec = 0, None
                for v in ligne:
                    if v == prec:
                        serie += 1
                    else:
                        if serie >= 5:
                            p += serie - 2
                        serie, prec = 1, v
                if serie >= 5:
                    p += serie - 2
                s = "".join("1" if v else "0" for v in ligne)
                p += 40 * (s.count("10111010000") + s.count("00001011101"))
        for r in range(taille - 1):
            for cc in range(taille - 1):
                if g[r][cc] == g[r + 1][cc] == g[r][cc + 1] == g[r + 1][cc + 1]:
                    p += 3
        sombres = sum(map(sum, g))
        p += 10 * (abs(sombres * 20 - taille * taille * 10) // (taille * taille))
        return p

    if masque is not None:
        return avec_masque(masque)
    return min((avec_masque(n) for n in range(8)), key=penalite)


def qr_svg(texte: str, module: int = 6) -> str:
    g = qr_matrice(texte)
    n, marge = len(g), 4
    chemins = "".join(f"M{c + marge},{r + marge}h1v1h-1z" for r in range(n) for c in range(n) if g[r][c])
    cote = n + 2 * marge
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {cote} {cote}" width="{cote * module}" '
            f'height="{cote * module}" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/>'
            f'<path d="{chemins}" fill="#000"/></svg>')
