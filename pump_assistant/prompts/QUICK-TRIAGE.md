# QUICK TRIAGE: SEI irrigation pump calls

Start here on any pump call. Each entry gives the order to check things and the guide to open next. **SAFETY.md applies to everything:** lock out, verify zero voltage, and wait **5 minutes** for the VFD DC bus (Yaskawa: until the charge LED is out, below 50 Vdc).

**Always first, on every call:**
1. Station type? (VFD lake station / well with control box / SubDrive well / fountain)
2. Fault on the keypad? Photograph it, plus the fault history and the nameplates.
3. Voltage on all legs.
4. Gauge pressure against keypad feedback.
5. Is the controller calling for water (zones actually on)?

Guides:
- [V] vfd-pump-stations.md
- [S] submersible-wells.md
- [C] centrifugal-and-turbine-lake-stations.md
- [T] pressure-tanks-cycle-stop-switches.md
- [F] fountains-aerators.md
- [M] flow-meters-transducers.md
- Fault tables are in fault-codes/.

---

## 1. No pressure
1. Is the pump running? If not, go to #5 "Won't start".
2. Running with 0 pressure: **loss of prime / air** (lake level, screen, suction leak) or **a major break** (amps high, flow high). A broken shaft or coupling shows **low amps**.
3. Check that the discharge valve is open and the check valve isn't stuck shut.
4. VFD codes to expect: LOP, LFB, NMS, LOSUC/LOWWL [V]. SubDrive: F1 underload, F14 broken pipe [V].
→ [C] for lake stations, [S] for wells.

## 2. Low pressure
1. Too many zones on, or a break? (NMS on Yaskawa: "Check for a blocked impeller, over cycling, or broken pipe", pdf p259.)
2. Partially clogged intake screen or impeller, worn impeller (Goulds causes 6-13).
3. Low voltage or a missing phase (Goulds cause 9). Check all legs: Sunshine Lake's low C leg is the example.
4. Wrong rotation after motor or utility work (3-phase).
5. Transducer reading wrong: compare with the gauge [M]. Setpoint changed: WetTech.
6. Station filter clogged: check the ΔP (Amiad) [M].

## 3. Short cycling (pump starts and stops rapidly)
1. Wells: waterlogged or failed tank, or pre-charge wrong. Pre-charge should be **2 psig below cut-in** (Amtrol pdf p4), or **5-10 psi below cut-in** with a CSV [T].
2. Leak downstream, or a check valve leaking back.
3. Pressure switch on the main line, a clogged switch nipple, or a band set too narrow [T].
4. VFD stations: **PoC Pump Over Cycle** (p265) means a leak, a tank problem, or the setpoint band.
5. Why it matters: Franklin max starts per 24 h are 100 for 1-5.5 HP single-phase and 50 for 7.5-30 HP single-phase, with at least 1 minute of run time per start (AIM pdf p6) [S].

## 4. Tripping breaker / overload
1. **Trips instantly:** a short or ground. Lock out and **megger** with the motor leads disconnected (never through a drive). In-well readings: <0.5 MΩ = damaged, 0.5-2 = OK, ≥2 = new (AIM pdf p30) [S].
2. **Trips after running:** high amps (compare with nameplate SF amps), low or unbalanced voltage (±10% limit; unbalance over 5% must be corrected, AIM pdf p20/p28), a bound pump, a hot control box, a bad breaker.
3. **Single-phase:** a start relay stuck closed keeps red-lead amps high (should drop within about 1 s, AIM pdf p33). An open run cap gives high black/yellow and low red.
4. **VFD:** oC, GF, oL1, PF, LF [V].
5. **Fountain GFCI trips:** Kasco p16 questions; random trips may need a local ground rod [F].

## 5. Won't start
1. Controller or timer not calling? Pressure switch contacts? Low-suction or low-level switch tripped (LOSUC/LOWWL)?
2. Breaker, fuses, disconnect. Voltage at the line side, then the load side.
3. VFD: keypad shows a fault, or it's waiting on auto-restart, or it's in Off/Hand. Read the fault and reset **once** after fixing the cause [V].
4. Single-phase **hums, won't start:** start cap or relay, low voltage, locked pump. Do the control box checks on AIM pdf p33-34 [S]. For a fountain that starts when spun: start capacitor (Kasco p16) [F].
5. SubDrive: read the flash or F code (F2 undervoltage, F3 locked, F5 open phase, F6 short) [V].

## 6. Runs but no water
1. Lake stations: lost prime, suction screen buried or gone (Warm Springs 10/22/26), suction line air leak, closed valve [C].
2. Wells: drawn down to the intake, broken drop pipe or shaft (low amps), clogged pump inlet, check valve installed backward or stuck [S].
3. Wrong rotation (3-phase): swap two leads at the disconnect, with it locked out.

## 7. Loss of prime
1. Lake level below suction / not enough submergence. Dry season is the classic cause.
2. Air leak on the suction side (couplings, gaskets, cracked fittings).
3. Foot valve or check valve not holding: the casing drains overnight.
4. Clogged intake screen pulling a vacuum.
5. Re-prime: fill the casing, bleed air, start with the discharge throttled. **Don't keep restarting on LOP.** Dry running destroys the mechanical seal.
→ [C]. Yaskawa LOP p257-258. Corsa case 168 is an example.

## 8. Cavitation / noise / vibration
1. Gravel or rattling sound plus fluctuating pressure means suction starved (NPSHA too low: high lift, clogged screen, undersized or long suction, partly closed suction valve). Goulds cause 12.
2. Running far right on the curve (break, too many zones, discharge head too low; Goulds cause 14).
3. Air entering the suction (bubbles, vortex at the intake).
4. Mechanical: worn bearings, loose mounting or piping, impeller rubbing or binding, misalignment on frame-mount units (Goulds causes 3, 16, 17).
5. Fountain wobble: a damaged prop (Kasco p16).

## 9. VFD faults
- Write the code exactly and look it up in fault-codes/<drive>.md. Don't guess.
- Most common at SEI:
  - Feedback and water: LOP / NMS / LFB / HFB / FDBKL.
  - Power: ov, Uv1, PF.
  - Motor: oC, GF, oL1, LF.
  - Heat: oH, oH1 (clean fans and filters).
- Reset once after addressing the cause. A repeat trip goes to **WetTech** with photos, voltages, and pressure readings [V].
- After a surge or lightning: check for blown components before resetting (Cypress Legends j4508, Wild Blue case 71).

## 10. High amps
1. Compare each leg with nameplate FLA and SF amps. Compute the unbalance. Over 2%: roll the leads. Over 5%: must correct (AIM pdf p20).
2. Low voltage (amps rise as voltage falls); check under load.
3. Pump running off the right end of the curve (a break or wide-open discharge).
4. A bound or dragging pump or bad bearings. A locked pump draws several times normal amps (AIM pdf p28).
5. A failing winding: megger and ohm [S].
6. Wrong motor FLA programmed in the VFD (E2-01 = motor nameplate full-load amps): WetTech.

## 11. Water hammer
1. Bad or slow check valve (slamming). A spring check close to the pump helps.
2. Tank pre-charge wrong or tank failed [T].
3. Quick-closing zone or master valves, or air pockets in the main.
4. VFD stop and decel settings: WetTech. Large stations: check the condition of the wafer check valve (Lely 10" wafer check).

## 12. Clogged intake screen
**Signs:**
- LOP, LFB, or NMS faults.
- Suction vacuum higher than normal.
- Cavitation noise.
- Flow dropping over weeks.
- Fountain flow fluctuating.

**Steps:**
1. Self-cleaning screens: check that the spray-bar or backwash supply line from the discharge is open and the screen rotates [C].
2. Schedule a dive (Gulfshore Yacht Service) to clean or inspect. Missing or damaged screens: get a replacement proposal (NEMW quoted Warm Springs q9312).
3. Station filters: check ΔP and flush (Amiad p50) [M].

---
Escalation contacts are in SAFETY.md: WetTech for VFDs, panels, and SCADA; NEMW for motors and screens; Gulfshore for dives; a licensed well driller for in-well problems.
