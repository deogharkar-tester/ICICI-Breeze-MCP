"""Synthetic instrument master for offline validation."""
from zipfile import ZipFile


def fixture(target, timeout, lot=65):
    with ZipFile(target, "w") as z:
        z.writestr("NSEScripMaster.txt", """Token,ShortName,ExchangeCode,LotSize,TickSize,Series,CompanyName
NIFTY 50,NIFTY,NIFTY 50,1,0.01,0,Nifty 50
NIFTY BANK,CNXBAN,NIFTY BANK,1,0.01,0,Nifty Bank
0012,RELIND,RELIANCE,1,0.01,EQ,Reliance Industries
13,NIFTYETF,NIFTYETF,1,0.01,EQ,ETF
""")
        z.writestr("FONSEScripMaster.txt", f"""Token,ShortName,ExchangeCode,LotSize,TickSize,InstrumentName,ExpiryDate,StrikePrice,OptionType
1,NIFTY,NIFTY 50,{lot},5,OPTIDX,29-Dec-2026,25000,CE
2,NIFTY,NIFTY 50,{lot},5,OPTIDX,29-Dec-2026,25000,PE
3,NIFTY,NIFTY 50,{lot},10,FUTIDX,29-Dec-2026,0,XX
4,CNXBAN,NIFTY BANK,30,20,FUTIDX,29-Dec-2026,0,XX
5,RELIND,RELIANCE,500,10,FUTSTK,29-Dec-2026,0,XX
6,RELIND,RELIANCE,500,5,OPTSTK,29-Dec-2026,1200.5,PE
""")
