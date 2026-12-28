# Component-specific knowledge

Verified on the reference project. Codes here are **starting points for a lookup**, not substitutes for one — run `parts.py lookup` on every code before using it.

## ESP32-S3-WROOM-1
- Pin table: datasheet §"Pin Definitions" (IO36/IO37 adjacent to IO38/IO39 — the mirroring error happened here). N16R8 / N8R8 (octal PSRAM) consume IO35–37; pick the variant before allocating pins.
- Antenna: place the antenna end **overhanging the board edge** per Espressif's hardware design guide; respect the keep-out on all layers.
- Bulk decoupling per Espressif reference (22 µF + 0.1 µF), no external crystal, no series resistors on native USB D+/D−. IO0 boot button: no large cap on IO0 (can trigger download mode).
- The Flux library symbol types GPIOs as inputs, so ERC flags nets driven only by the ESP32 as "undriven" — a known false positive; record it.
- LCSC C2913202 (N16R8); "Standard Only" at JLC.

## RAK3112 (ESP32-S3 + SX1262 module)
- LCSC C51883855. Pre-certified, integrated LoRa + TCXO + matching; removes discrete RF layout. JLC description says 863 MHz — **confirm the band variant** and flash/PSRAM size from the RAK datasheet before choosing. Evaluate at architecture time.

## WAGO 2060-452 / 2060-453 (SMT push-in terminals; LCSC C2765055 / C2765056, Extended)
- Not in Flux's stock library at the time — build as a library part (two pads per pole → pins `P1a`/`P1b`, shorted in schematic).
- Orientation: the **long** SMT pads are on the wire-entry side (flush with the body); the short pads on the back overhang ~0.4 mm. Flux's 3D model labels were **correct**; the placer put the back face toward the edge. Put "wire-entry face toward the board edge; verify by pad overhang; copper ≥ 0.5 mm from edge" into the layout brief as a precondition. Rotating 180° moves pin 1 — silk polarity labels must follow.
- 2060-453 is "Standard Only" PCBA. Check JLC's placement preview — CPL rotation came out 0 for rotated WAGOs.

## WS2812B-2020
- Use **WS2812B-2020-V6** (V_IH 0.55 × VDD, works from a 3.3 V MCU); older revisions and SK6812 variants need higher V_IH. Pins: **1 = DO, 2 = GND, 3 = DI, 4 = VDD** (commonly drawn wrong).
- VDD minimum is 3.3 V — on a 3.3 V rail with tolerance and switch drop you're below minimum; budget it honestly or power from a higher rail.
- Moisture-sensitive (bake). LCSC C52917434.

## SHT40 / SHT4x
- 4 pins + exposed pad; I²C address fixed by suffix (AD1B = 0x44) — there is no ADDR pin. No copper flood under the sensor; leave the die pad unsoldered per Sensirion layout guidance.
- Use the **-AD1B-R3** reel (C2848306); the Flux library -R2 footprint had a centre copper pad.

## USB-C (sink)
- CC1/CC2 pull-downs **5.1 kΩ** (Rd). Flux library parts defaulted to 10 kΩ — check the LCSC property value, not just the schematic label.
- A6/B6 = D+, A7/B7 = D− (tie pairs; don't cross). HRO TYPE-C-31-M-12 (C165948): shell tabs are THT — confirm with the user whether they hand-solder them. The tabs get paste on the connector's side only, **never the opposite side**; if the user hand-solders them, no paste at all. The two unplated locating pegs get none. A board was ordered with paste on both sides of the tabs because the footprint had `*.Paste`; check the footprint you were given.

## Small-signal parts with confusing pinouts (double-check)
- SN74LVC1G17 DBV (SOT-23-5): **1 = NC, 2 = A, 3 = GND, 4 = Y, 5 = VCC**.
- PESD3V3L5UY (SOT-363, not "TSSOP-6"): common anode on pin 2. Package name matters — Flux picks footprints by it.
- SOT-23 BJTs: JEDEC (1 = B, 2 = E, 3 = C) vs some Chinese datasheets that label differently — quote the specific datasheet (S8050 J3Y C2146).
- 4-pad tact switches (TS-1187A): pins are internally tied in pairs — specify topologically ("either terminal of pole A").
- INA219: SOT-23-8 and SOIC-8 have different pin orders.

## Power parts
- Charger/regulator feedback: recompute float/MPPT/output voltages from chosen resistors every time a value changes.
- P-FET high-side switches on rails above ~5 V can't be turned off directly by a 3.3 V GPIO — use an N-FET level shift. Reverse-polarity FET V_DS rating must exceed the TVS clamp, not just the nominal input.
- Power inductors > 2 A in 6045 are thin at JLC; widen the footprint (7045/8040) or pre-approve alternates.
- 0603 C0G compensation values (18 pF, 470 pF) went to zero stock; choose values with stock or pre-approve X7R.
- Thermal-pad regulators (LMR33630, TPS63020): decide via-in-pad (unfilled is fine at low average power).

## Connectors
- Ribbon-cable headers: no SMT right-angle 1×7 at LCSC (two butted SMT headers rejected on tolerance stack-up) — THT may be unavoidable; surface it as a decision.
- 2.54 mm female 1×4 sockets for off-board modules: no SMT option at LCSC at the time.
- JST PH battery: SMT side-entry S2B-PH-SM4-TB (C295747) exists — prefer over THT B2B-PH-K-S.
