# -*- coding: utf-8 -*-
"""Proposed meta descriptions: under 160 chars, and no em dashes.

Two separate changes, kept separate so they can be approved separately:
  TRIM    - the 13 descriptions over 160 chars, which Google truncates mid-sentence
  DASH    - swapping the em dash for a colon, per the no-em-dashes writing rule
            (CLAUDE.md applies it to meta descriptions explicitly)

Hand-written rather than generated: these are the sentence a searcher reads before deciding
to click, and they carry Kevin's voice.
"""
import json, re, sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import os
# tools/seo/<this file> -> the site root. Run from anywhere: the paths below are relative to the root.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

# the 13 over-length ones, rewritten to fit and to drop the em dash
TRIM = {
 "Argentina": "Field notes from Argentina: Patagonia's El Calafate and El Chaltén, Buenos Aires and Iguazu Falls. Glaciers, Fitz Roy, steak, tango and where to stay.",
 "Australia": "Field notes from Australia's east coast: Cairns, the Whitsundays, Noosa, Brisbane, Byron Bay and Sydney. Reef, rainforest, beaches and where to stay.",
 "Chile": "Field notes from Chile: the Torres del Paine W Trek, Punta Arenas, Puerto Natales and Santiago. Glaciers, king penguins, granite towers and where to stay.",
 "Colombia": "Field notes from Colombia: Medellín, Cartagena, the San Bernardo Islands and Santa Marta. Comuna 13, walled cities, floating hostels and jungle beaches.",
 "Croatia": "Field notes from Croatia: Split, Dubrovnik and the island of Hvar. Roman ruins, walled cities, Adriatic islands and where to eat and stay on the coast.",
 "Egypt": "Field notes from Egypt: the Pyramids of Giza, Cairo, Luxor's temples, the Valley of the Kings and Aswan. Where to eat, drink and stay along the Nile.",
 "Estonia": "Field notes from Estonia: Tallinn's medieval old town, city walls, the Vabamu occupation museum and the Telliskivi creative district. Where to eat and stay.",
 "Georgia": "Field notes from the country of Georgia: Tbilisi, Kazbegi, the Kakheti wine region and Svaneti. Ancient churches, Soviet monuments, wine and the Caucasus.",
 "India": "Field notes from India: Delhi, Varanasi and Agra for the Taj Mahal. Mughal forts, the Ganges ghats, incredible vegetarian food and where to stay.",
 "Indonesia": "Field notes from Indonesia: Bali by zone, from Canggu and Seminyak to Ubud, the clifftop south around Uluwatu and the quiet north. Beach clubs and temples.",
 "Montenegro": "Field notes from Montenegro: Kotor, the Bay of Kotor, Perast and the Adriatic coast. Walled old towns, a fjord-like bay, boat tours and a sunrise hike.",
 "Sweden": "Field notes from Sweden: Stockholm's old town, palaces and food halls, plus design-forward Malmö across the bridge from Copenhagen. Where to eat and stay.",
 "Germany": "Field notes from Germany: Munich and Oktoberfest, the world's greatest beer festival, plus the city's squares, beer gardens and river.",
 "Guatemala": "Field notes from Guatemala: Antigua, the Acatenango volcano hike, Lake Atitlán and El Paredón. Mayan markets, colonial ruins and where to eat and stay.",
 "Tanzania": "Field notes from Tanzania: the Serengeti and Ngorongoro Crater safari, and the spice island of Zanzibar. Stone Town, the beaches and where to stay.",
}


def dash_swap(d):
    """`Field notes from X — rest` -> `Field notes from X: rest`; later dashes become commas."""
    if "—" not in d:
        return d
    head, _, rest = d.partition(" — ")
    rest = rest.replace(" — ", ", ")
    return "%s: %s" % (head, rest)


def main():
    os.chdir(ROOT)
    rows = json.load(open(".tmp/seo_proposals.json", encoding="utf-8"))
    out = []
    print("%-13s %-4s %-4s %s" % ("country", "old", "new", "change"))
    for r in rows:
        old = r["desc_old"]
        if r["country"] in TRIM:
            new, kind = TRIM[r["country"]], "TRIM+DASH"
        elif "—" in old:
            new, kind = dash_swap(old), "DASH"
        else:
            new, kind = old, "none"
        r["desc_new"], r["desc_change"] = new, kind
        out.append(r)
        if kind != "none":
            flag = "  <-- STILL OVER" if len(new) > 160 else ""
            print("%-13s %-4d %-4d %s%s" % (r["country"][:13], len(old), len(new), kind, flag))
    json.dump(out, open(".tmp/seo_proposals.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    over = [r for r in out if len(r["desc_new"]) > 160]
    print("\nstill over 160: %d | em dashes left: %d"
          % (len(over), sum(1 for r in out if "—" in r["desc_new"])))


if __name__ == "__main__":
    main()
