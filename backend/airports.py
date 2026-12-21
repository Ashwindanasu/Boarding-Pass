"""India airports + International sector check - Web Checkin / Boarding Pass (web.py) and Flown (Flown/web.py) share this."""
import re

# India airports (IATA). Sector-la idhula illaadha code irundhaa = International
INDIA_AIRPORTS = frozenset("""
AGR AGX AIP AJL AKD AMD ATQ AYJ BBI BDQ BEK BEP BHJ BHO BHU BKB BLR BOM BPM BUP CBD CCJ CCU CDP CJB CNN COH COK
DAE DBD DBR DED DEL DEP DGH DHM DIB DIU DMU GAU GAY GBI GDB GOI GOP GOX GWL HBX HDO HGI HJR HSR HSS HYD IDR
IMF ISK IXA IXB IXC IXD IXE IXG IXH IXI IXJ IXK IXL IXM IXN IXP IXQ IXR IXS IXT IXU IXV IXW IXY IXZ JAI JDH
GOA JGA JGB JLG JLR JRG JRH JSA KBK KJB KLH KNU KQH KTU KUU LKO LTU LUH MAA MYQ MZU NAG NDC NMI NVY PAB PAT PBD
PGH PNQ PNY PUT PYB PYG RAJ RDP REW RJA RPR RQY RUP SAG SDW SHL SLV SSE STV SXR SXV TCR TEI TEZ TIR TJV TNI
TRV TRZ UDR VDY VGA VNS VTZ ZER
""".split())


def international_codes(sector) -> list:
    """Sector-la India-kku veliya irukkura airport codes ('MAA-DXB' / 'DEL->DXB->DEL' -> ['DXB']).
    Airport codes (3 letters) mattum paarkkum: city name ('Chennai - Dubai') / sector illana [] (domestic-aa edukkum)."""
    words = [w for w in re.split(r"[^A-Z]+", str(sector or "").upper()) if w and w != "TO"]
    if not words or any(len(w) != 3 for w in words):
        return []
    return [c for c in dict.fromkeys(words) if c not in INDIA_AIRPORTS]
