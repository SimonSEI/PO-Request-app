# Safety rules for every pump call (read before any hands-on step)

These come first. Every other guide in this library assumes them.

## Lockout/tagout and stored energy
- De-energize and lock out at the disconnect or breaker feeding the panel, then **verify zero voltage with a meter** (test the meter on a live source first) before touching wiring, terminals, capacitors, contactors, or the motor leads. Follow OSHA 29 CFR 1910.147 and SEI's own LOTO procedure.
- **VFDs hold a lethal charge after power is off.** Yaskawa: "After the power has been turned OFF, wait at least five minutes until the charge indicator extinguishes completely before touching any wiring, circuit boards or components" (iQpump1000 manual TOEPYAIP1W01, pdf p10). The charge LED goes out when the DC bus is below 50 Vdc. Still wait the time on the drive's warning label (pdf p25). Measure the DC bus (+ to -) before touching anything.
- Franklin SubDrive/MonoDrive: wait 5 minutes after power-down for internal voltage to dissipate before opening it up or changing DIP switches (SubDrive15/20/30 NEMA 3R owner's manual, pdf p32).
- Grundfos CUE: the minimum waiting time depends on voltage and size. Use the table in the CUE manual (pdf p5) or the nameplate.
- Single-phase control boxes: capacitors can hold a charge. Discharge them safely before an ohmmeter test. Franklin's control box ohmmeter tests are done with the power OFF; only the voltage and amp checks are done with power ON (AIM manual, pdf p33-34).
- A VFD fed from a bypass or a second source, a generator, or a station with two drives may have **more than one source**. Lock out all of them.

## Arc flash
- Opening a live 230/460 V panel to take readings exposes you to arc flash. Wear the PPE category the panel label requires, use insulated tools and CAT III/IV meters, and stand to the side when you operate disconnects. Yaskawa's Arc Flash and PPE supplement is filed at manuals/yaskawa/yaskawa_arc_flash_PPE_supplement_TOEPYAISUP10.pdf.
- Live voltage and amp readings are the only work done energized, and only with the right PPE. **Never** do repairs, wire changes, splicing, or component swaps energized.
- Panels hit by lightning or a surge (for example, Wild Blue case 71: "all electronics are blown and shorted") get de-energized and checked for shorts before anyone resets breakers.

## Water and pressure
- Bleed system pressure to 0 PSI and close the isolation valves before opening pumps, check valves, filters, tanks, or transducer fittings.
- Pressure tanks: only adjust pre-charge with the tank isolated and at 0 water pressure. Amtrol warns about explosion hazard and says not to raise pre-charge on a tank in service that shows exterior corrosion or reduced cycle time (Well-X-Trol IO, pdf p2-3).
- Lake work: lake and diver work (intake screens, lake submersibles, fountains) follows SEI's pump-diving procedures (/workspace/shared/pump/pump-diving-procedures.docx). Watch for alligators. Fountains and lake pumps must be locked out at shore before anyone enters the water. Kasco: "Under NO CIRCUMSTANCE should anyone enter the water with the electrical equipment plugged in" (Kasco J-series OM, pdf p3).

## When to stop and call someone
- **WetTech** (SEI's pump station sub), Tom 941-315-4327, office@wettec.biz: VFD replacement or programming, iQpump parameter changes, SCADA/Netbiter issues, station rebuilds, anything inside a WetTech-built panel beyond reading the fault and resetting it once.
- **Naples Electric Motor Works (NEMW)**, Paul 239-777-0797, office 239-591-1313: motor rewinds/replacements on larger centrifugal and turbine motors, megger/amp reports, and intake screen proposals (they did Warm Springs, 10/22/26).
- **Gulfshore Yacht Service**, Jordan 239-450-1207: quarterly diving, which covers intake screen cleaning and inspection and lake suction lines.
- **Licensed well driller** (e.g., Labelle Well Drilling): pumps stuck in a well, broken drop pipe below the well seal, well casing problems (Hodges case 4/136, Homewood Suites case 113).
- **Electrician / FPL**: utility-side voltage problems, a single-phasing service, blown utility fuses, or a bad main breaker.
- No remote pump commands through Argos/SCADA. Pump Manager only reads alarms.
