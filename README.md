# Peshawar High Court cause list

```
app.py, data_loader.py          Streamlit dashboard (2024 se; oopar Bench chunein)
data/peshawar/cases/            2017-2025 har saal ki ek file, 2026 mahine-war
data/peshawar/pdf_log.csv       har PDF: save hui, chhori gayi ya roki gayi, aur kyun
data/peshawar/update_log.csv    har din har bench ke kitne cases (khali din yahan nazar aata hai)
scraper/update_peshawar.py      roz ka scraper
scraper/peshawar_parser.py      PDF ka parser (paanchon benches)
scraper/peshawar_judges.py      judges ke durust naam
scraper/clean_peshawar.py       purani combined file ko saaf karta hai (ek dafa chal chuka)
.github/workflows/update_peshawar.yml   roz 3 dafa khud chalta hai
```

Dashboard: `pip install -r requirements.txt` phir `streamlit run app.py`

Scraper haath se: `pip install -r scraper/requirements.txt` phir `python scraper/update_peshawar.py`.
Purana mahina dobara: `python scraper/update_peshawar.py 2026-06`

Purana `daily_update.yml` repo se hata dein, warna dono scrapers sath chalenge. `downloads/` bhi repo mein nahi chahiye.

## Scraper kaise kaam karta hai

- Court ki website ek hi page par paanchon benches ki PDFs deti hai. Bench ka naam PDF ke andar se parha jata hai (`City`).
- Revised list purani ki jagah leti hai; supplementary list sath jurti hai.
- Har PDF ke cases alag program se dobara gine jate hain. Ginti na mile to PDF save nahi hoti, `rejected/` mein jati hai aur issue khulta hai.
- Scan ki hui PDFs OCR (tesseract) se parhi jati hain: `Quality = ocr`. In mein naam ki choti ghalti ho sakti hai.
- Tentative lists aur Subordinate Judiciary Service Tribunal ki lists chhori jati hain.

## Columns

- `City`: Peshawar, Abbottabad, Mingora, Bannu, D.I.Khan. Mingora ki list par court number nahi hota.
- `Listing`: `Hearing`, `Deleted` ya `Registrar`. Dashboard sirf `Hearing` ginta hai.
- `Judge_Source`: `pdf` (asal), `neighbour` (usi court ki aage peeche ki rows ka bench; test mein 95% durust), `deleted list`, ya khali.
- `Quality`: `ok`, `ocr`, `repaired` (wohi System ID doosre din saaf chhapa tha), `partial` (case number ya parties adhoori).
- `Linked_Cases`: isi row mein likhe doosre cases. `Case_Text`: asal text. `Source_File`: PDF (September 2026 se).

## Kami

- September 2026 se pehle sirf Peshawar ki principal seat hai, aur woh purani combined file se saaf kiya gaya hai: 2024 se August 2026
  tak bohat si rows adhoori hain. Agar website purane mahine deti hai to scraper se dobara utarna is ka asal hal hai.
- September 2026 se pehle case numbers mein aksar `-P` lagta tha (`W.P 12-P/2022`), ab PDF mein nahi hota.
