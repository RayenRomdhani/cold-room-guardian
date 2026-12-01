# Documentation index

## Deliverables

| Document | Content |
|---|---|
| [Technical report (PDF)](report/report.pdf) | the full Phase 2 report; also as [Word](report/report.docx) and [Markdown](report/report.md) |
| [Pitch slides](pitch/deck.pptx) | the pitch deck, demo video embedded on slide 8 ([slide images](pitch/render/)) |
| [Demo video](pitch/demo.mp4) | 94 s, no sound: the ESP32 in Wokwi, then a power cut on the live web view and in Telegram |
| [Pitch script](pitch/script.md) | speaker script with timing, the same text as the deck's speaker notes |
| [Jury Q&A](pitch/qa.md) | short answers to the hardest jury questions |
| [User manual](user_manual.md) | for the owner, the installer and the demo operator |

## Design and engineering

| Document | Content |
|---|---|
| [Architecture](architecture.md) | system overview, data flow, REAL and TWIN modes ([drawn version](figures/system_architecture.html)) |
| [Interface contract](interfaces.md) | CSV format, MQTT topics and message formats |
| [JSON Schemas](schemas/) and [examples](examples/) | machine-checkable form of the contract, validated by `tests/test_contract.py` |
| [Firmware guide](../firmware/README.md) | ESP32 sketch, Wokwi set-up, REAL and TWIN modes |
| [Circuit guide](../firmware/circuit/README.md) | analog front-end in CircuitJS, with hand calculations |
| [Figures](figures/) | schematic, [bill of materials](figures/bom.csv), [wiring](figures/wiring.html), live-view screenshots, Wokwi run |

## Quality and traceability

| Document | Content |
|---|---|
| [Audit of the team inputs](audit.md) | what each group handed over, checked line by line |
| [Corrections log](changes.md) | every number that changed from the team's original scripts, and why |
| [Project brief](cold_room_brief.pdf) and [Phase 1 poster](phase1_poster.pdf) | context documents |

Result figures and tables are in [`../results/`](../results/README.md); the analysis notebook is in [`../notebooks/`](../notebooks/README.md).
