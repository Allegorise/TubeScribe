"""Pomocný skript: nakreslí ikonu aplikace (ikona.ico + ikona.png + ikona_nahled.png).

Není součástí aplikace — ikona už je zabudovaná v TubeScribe.exe. Spouští se jen
při změně vzhledu ikony; poté je potřeba znovu sestavit .exe.
Spuštění: python vytvor_ikonu.py  (po dokončení otevře náhled)
"""

import os
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 1024  # kreslí se ve velkém a zmenšuje (hladké hrany)
SLOZKA = Path(__file__).parent


def prechod(velikost, barva1, barva2):
    """Diagonální přechod z levého horního do pravého dolního rohu."""
    svisly = Image.linear_gradient("L").resize(velikost)
    vodorovny = svisly.rotate(90)
    maska = ImageChops.add(svisly, vodorovny, scale=2)  # (x + y) / 2
    return Image.composite(Image.new("RGB", velikost, barva2), Image.new("RGB", velikost, barva1), maska)


def squircle_maska(velikost, polomer):
    m = Image.new("L", (velikost, velikost), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, velikost - 1, velikost - 1), polomer, fill=255)
    return m


def pozadi():
    platno = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    barvy = prechod((S, S), (255, 94, 98), (176, 24, 92))  # korálová → purpurová
    # jemný lesk nahoře
    lesk = Image.new("L", (S, S), 0)
    ImageDraw.Draw(lesk).ellipse((-S * 0.3, -S * 0.75, S * 1.3, S * 0.42), fill=40)
    lesk = lesk.filter(ImageFilter.GaussianBlur(60))
    barvy = Image.composite(Image.new("RGB", (S, S), (255, 255, 255)), barvy, lesk)
    platno.paste(barvy, (0, 0), squircle_maska(S, 230))
    return platno


def stin(platno, tvar_maska, posun=(0, 26), rozmazani=38, sila=110):
    s = Image.new("RGBA", (S, S), (40, 0, 20, 0))
    alfa = tvar_maska.point(lambda p: p * sila // 255).filter(ImageFilter.GaussianBlur(rozmazani))
    s.putalpha(ImageChops.offset(alfa, *posun))
    return Image.alpha_composite(platno, s)


def play_badge(platno, cx, cy, r, okraj):
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    platno = stin(platno, m, posun=(0, 18), rozmazani=30, sila=120)
    d = ImageDraw.Draw(platno)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255))
    d.ellipse((cx - r + okraj, cy - r + okraj, cx + r - okraj, cy + r - okraj), fill=(24, 24, 32))
    t = r * 0.42  # trojúhelník mírně vpravo kvůli optickému středu
    d.polygon([(cx - t * 0.75, cy - t), (cx - t * 0.75, cy + t), (cx + t * 1.05, cy)], fill=(255, 255, 255))
    return platno


def velka_ikona():
    platno = pozadi()

    # dokument s řádky přepisu
    x0, y0, x1, y1 = 262, 196, 702, 772
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).rounded_rectangle((x0, y0, x1, y1), 64, fill=255)
    platno = stin(platno, m)
    d = ImageDraw.Draw(platno)
    d.rounded_rectangle((x0, y0, x1, y1), 64, fill=(255, 255, 255))
    radky = [(0.80, (229, 57, 84)), (0.62, (245, 190, 202)), (0.74, (245, 190, 202)),
             (0.50, (245, 190, 202)), (0.66, (245, 190, 202))]
    for i, (delka, barva) in enumerate(radky):
        y = y0 + 96 + i * 84
        sirka = 34 if i == 0 else 28
        d.rounded_rectangle((x0 + 64, y, x0 + 64 + (x1 - x0 - 128) * delka, y + sirka), sirka // 2, fill=barva)

    return play_badge(platno, 712, 716, 176, 22)


def mala_ikona():
    platno = pozadi()
    return play_badge(platno, S // 2, S // 2, 330, 0)


def main():
    velka, mala = velka_ikona(), mala_ikona()
    velikosti = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    obrazky = [(mala if v <= 32 else velka).resize((v, v), Image.LANCZOS) for v in velikosti]
    obrazky[-1].save(SLOZKA / "ikona.ico", sizes=[(v, v) for v in velikosti],
                     append_images=obrazky[:-1])
    velka.resize((512, 512), Image.LANCZOS).save(SLOZKA / "ikona.png")
    # náhled všech velikostí vedle sebe
    nahled = Image.new("RGBA", (sum(velikosti) + 12 * len(velikosti), 280), (243, 243, 246, 255))
    x = 6
    for v, obr in zip(velikosti, obrazky):
        nahled.alpha_composite(obr, (x, 140 - v // 2))
        x += v + 12
    nahled.save(SLOZKA / "ikona_nahled.png")
    print("Hotovo:", SLOZKA / "ikona.ico")
    # ukázat výsledek (jinak by se po dvojkliku jen mihlo okno konzole)
    os.startfile(SLOZKA / "ikona_nahled.png")


if __name__ == "__main__":
    main()
