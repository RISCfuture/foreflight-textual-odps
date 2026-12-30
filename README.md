# Textual ODPs — ForeFlight content pack

A ForeFlight content pack that draws FAA textual obstacle departure
procedures (ODPs) as a planview KML layer, nationwide. ForeFlight shows a
textual ODP only as text in the FAA's Takeoff Minimums PDF under Airport →
Procedures; this pack extracts that text from the born-digital PDF, parses
it against NASR data, then draws the routing — climb, turns, and navaid
tracking — directly on the map. Rebuilt every 28-day NASR cycle by
GitHub Actions.

## Install in ForeFlight

On the iOS device that has ForeFlight installed, open this link in Safari:

**[Install the ODP layer][install]**

When the preview appears, long-press or pull the page down and tap **Open
in ForeFlight**. The pack downloads into **More → Downloads** and the
layer turns on under **Maps → Layers**.

The link goes through GitHub's `releases/latest` redirect, so bookmarking
it once keeps pulling the current NASR cycle — when ForeFlight flags the
pack as expired (every 28 days), just tap it again. A daily CI job polls
the FAA and publishes a new release within a day of each cycle's effective
date.

[install]: https://foreflight.com/content?downloadURL=https%3A%2F%2Fgithub.com%2FRISCfuture%2Fforeflight-textual-odps%2Freleases%2Flatest%2Fdownload%2FTextual.ODPs.zip

## What is drawn

For each airport with a DEPARTURE PROCEDURE or VCOA section that resolves
with certainty:

- Initial climb, climbing turns, and turns at a fix or altitude. A turn
  printed apart from the climb that follows it ("turn right, climb via
  heading 230° to intercept OLM R-009") is that climbing turn. An altitude
  printed "or above" ("climb to 2000 or above") is labelled as a minimum,
  and "MCA 2000" after a leg flown to a fix labels that fix `≥2000'`.
- Direct-to-navaid and heading legs flown to an altitude, including
  "climb runway heading", which follows the runway's own course
  (`rwy hdg`), and a climb that names no heading at all ("climb to 1200
  before turning left"), drawn straight out along the runway and labelled
  with its altitude alone. A direct to a fix the runway's own course
  reaches ("climb direct BAM VORTAC") flies straight on to it.
- Radial intercepts and tracking to an altitude, fix, DME distance, or the
  navaid; an altitude climbed to on the way to a fix ("to 3000 via FSM
  R-064 to FSM VORTAC", "R-242 to SAC VORTAC to 2000", or on a turn direct:
  "climbing right turn to 7000 direct RAP VORTAC") is labelled where the
  leg ends. One before "direct" on a plain climb ("climb to 7000 direct IDA
  VOR/DME") may be reached before the climb turns toward the fix, so that
  route is not drawn. A radial ended by a second navaid's ("on TED VOR/DME
  R-210 and ENA VOR/DME R-028 to ENA VOR/DME") is flown until the second
  radial is crossed, then the second to its navaid. A heading climbed to an
  altitude, then "direct" to a navaid ("climbing left turn to 5000 on
  heading 200° direct ILA VORTAC"), is flown to that altitude first. A
  radial leg to an altitude the schematic climb would reach only beyond the
  fix the route flies to next along that radial (a hold there, or the
  radial flown on to a fix: "intercept CVV R-247 to 5400... proceed on CVV
  R-247 to JIGEB") ends at that fix. A shared tail along a radial printed
  without "inbound" or "outbound" goes on the way every route into it
  already tracks the radial, when its end lies ahead of each. A route that
  turns onto a radial's course beside the radial ("climbing right turn to
  3000 via FSM R-064") joins it from within 0.5 NM or within half-scale
  deflection of it (5° as seen from the navaid, at most 2 NM); a runway's
  route whose printed heading runs within 15° of its radial ("heading 164°
  and FFU R-341") joins it from within half-scale. More than 0.5 NM off,
  the route converges on the radial at 20°; any farther off, it is not
  drawn. A heading printed with no terminator is held until the radial that
  follows it is intercepted ("heading 170°, thence ... on RZS R-185"). A
  turn to intercept a radial with no heading printed ("climbing left turn
  to intercept PUB R-274") turns the published way onto a schematic,
  unlabelled 45° intercept heading, on the side of the radial the turn
  leaves the aircraft. A turn that would roll out on the radial's course
  within 0.5 NM of it rolls out there and converges on the radial at 20°.
  It is not drawn when the published turn onto the 45° or 20° heading and
  the one onto the radial's course differ by more than 45° (as for a route
  already converging on the radial), nor when that turn exceeds 270°, so a
  short turn the other way would reach the heading. With no turn direction
  printed ("then intercept CVV R-014"), it is drawn only from a route
  already on the radial, which turns the shorter way onto the radial's
  course; a visual climb's route is on it when the point it crosses is. A
  radial printed without "inbound" or "outbound" takes the sense the text
  gives it elsewhere: the same radial flown next, a crossing of its navaid
  next when nothing else ends it ("to intercept FRA VORTAC R-230. Cross FRA
  VORTAC at or above 6000"), or a speed limit on it ending established on
  it ("until established direct RIW VOR", or, on a visual climb flying it,
  "until established on VXV R-336 southeast bound"). A visual climb's route
  on a heading toward the navaid that nearly parallels its radial ("cross
  Sandpoint airport at or above 5000, then on heading 184° and COE R-360")
  joins the radial only when the point it crosses is on it and no turn is
  printed.
- Magnetic bearings and courses from or to a navaid ("climb on bearing
  054° from ADK NDB/DME to 4400", "via 281° bearing to ILI NDB", "heading
  147° and on 162° course to HLE NDB"), flown as its radial outbound or
  inbound and labelled as printed (`054° from ADK`, `281° to ILI`). One
  to a navaid ends there unless the text ends it sooner. A course that
  names no navaid it runs from or to ("on course 250°") is not drawn.
- "Proceed on course" after a runway's legs as a short dashed stub, bent
  toward any published turn restriction. A published direction ("before
  proceeding northbound", read against true north) turns the stub onto
  it in dashes, the shorter way unless the text names the side; two
  directions ("before turning west or northwest") name no one course, so
  the route ends without a stub. A VCOA that only proceeds on course
  draws just its circle, and the stub leaving it when the text names one
  direction. A route that ends "then on assigned route", "then on assigned
  heading", "for assigned route" or "then as filed" is drawn the same way
  as a bare "proceed on course": ATC takes the aircraft from there, so the
  route draws as far as it is published and ends in the stub. A route
  ending "continue climb to MEA of intended route", the route leaving the
  procedure, is drawn the same way.
- Departures from a sea lane ("Sea Lane 14, climb on heading 140° ..."),
  drawn as from a runway between NASR's ends for the water runway (`14W`,
  `32W`); "Rwy 6" at a seaplane base with no runway 6 but sea lane 6 names
  the sea lane. Departures from the center of a helipad the text names by
  NASR's designator for it ("Helipad H1"), when the first leg is a heading
  or a fix flown straight from the pad. A helipad named any other way
  ("East Helipad", or "Helipad C" where NASR lists H1 to H5) names no pad
  NASR places, so its route is not drawn and the "ODP NOT SHOWN" label
  names it (`EAST HELIPAD`).
- A route written for all runways ("All runways, climb direct ILA VORTAC.")
  is flown from every runway end NASR gives the airport, not from its sea
  lanes or helipads. It is not drawn beside any other route in the section,
  which could be flown from the same runway instead of it, nor when it
  climbs within a heading range. A route written for all sea lanes is not
  drawn.
- Alternative climbs for one runway that differ only in altitude and turn
  direction ("climb heading 167° to 2700 before turning right. Climb
  heading 167° to 3400 before turning left."), each drawn to its own stub.
- Climb-in-hold racetracks, including a hold flown only "if required" or
  "if not at MEA/MCA", drawn as any hold is.
- Airways, from NASR's airway points and MEAs. A heading flown "to
  intercept V-23" ends where it first crosses the airway, labelled with
  it (`V23/T261` for airways printed as one, which must cross within
  0.5 NM of each other). Routes along airways ("westbound on V326 to
  GINNA or eastbound on V186 to DARTS") follow the airway's points to
  their fix, each ending the route in its own arrowhead. A radial flown
  "to airway MEA" climbs to the MEA NASR publishes for the airways
  leaving the navaid along it; it is not drawn unless they agree on it
  and the climb reaches it while an airway still runs along the radial
  at that MEA. A radial printed with its airway ("PXR R-260 (V16)") is
  drawn only when the airway runs along it, and a fix crossed at an
  en-route minimum ("to RIGBY INT to MEA for route of flight") is
  labelled with it.
- Heading ranges ("climb on a heading between 350° CW to 162° from DER")
  as a fan from the turn-start point, beside the route flown on "all
  other courses": the route splits there into a line along each limiting
  heading, each turning off the arriving course as any other turn does
  (the published way; else the way that stays within the range, where only
  one does; else the shorter) and ending in an arrowhead, with a
  light dashed arc between them. Each fan is labelled with its runways
  and the range as printed, keeping every heading, CW/CCW, printed turn
  and altitude, on as few lines as ForeFlight shows whole (it elides the
  middle of a label over 22 characters): the runways lead the first line
  (`35L/R hdg 313° CW 172°`), which drops its `hdg` only to make room for
  them or to save a line (`16L/R 213° CCW 353°`, `11 320° CW 220° 3000'`);
  otherwise they stand on a line of their own. Alternative sectors stay
  stacked under the first (`25 hdg 317° CW 083°` over `or 206° CCW 083°`).
  Parallel runways that depart alike share one fan, drawn from between
  their turn-start points. The label stands in or just beyond its own
  fan, clear of other labels, lines and fans where it can.
  A diverse departure limited to a sector ("diverse departures authorized
  300° to 120° CW") is drawn the same way; a climb gradient printed with
  it ("..., w/min climb of 302 ft/NM to 600", "..., requires climb
  gradient 254 to 800", "... with a std. climb gradient of 200 ft/NM", or
  a "Std w/min climb ..." sentence after it) changes nothing drawn. A
  minimum climb gradient given for the other headings instead ("or min.
  climb of 415 ft per NM to 1600 for headings 101° through 314°") names no
  route, so only the fan is drawn; so does one named in several clauses
  that together leave out exactly those headings ("... for a heading
  between 315° CW to 063°, and min climb of 240 ft per NM to 2300 for a
  heading between 064° CW to 109°"). A restriction to turning one way
  ("Right turn to departure heading only") is read only when every
  heading of the range lies on that side of the runway's heading, and
  changes nothing drawn; so does the airspace a range is printed to avoid
  ("... from DER to avoid R-2916 and unmarked tethered balloon up to 14000
  MSL"). A range that follows another leg ("climb on heading 284° to 8000,
  then on a heading between 070° CW to 100°") is not drawn when every
  heading in it is over 90° off the aircraft's course and no turn is
  printed, since either way round could be meant.
- A branch at the fix a route has just reached, by the course departing
  it ("aircraft departing MZB VORTAC R-180 CW R-360 climb on course. All
  others climb in MZB VORTAC holding pattern ..."), as a fan from that
  fix whose edges run straight out along the limiting radials ("on
  radials 161° CW 336°" names them too), or headings ("aircraft
  departing MENDO INT heading 230° CW 150°"), beside the route all
  others fly on from the fix. The fan is labelled with the fix and the
  sectors as printed, and any turn onto the course (`MZB R-180 CW
  R-360`, `LT BTG R-160 CW R-329`). The other branch may instead name
  exactly the courses the sectors leave out ("Departures via GUP R-243
  CW R-189 climb in GUP holding pattern ..."). A branch is not drawn
  when the route has not reached its fix (one from the runway: "Rwy 3,
  turn right, aircraft departing FLG VOR/DME R-160 CW R-175 ..."), for
  sectors of another navaid or an airway ("aircraft departing NIKOL on
  V244 ..."), when a sector climbs to an altitude of its own, nor when
  the other branch does ("to cross PDZ VORTAC at or above: R-141 CW
  R-230 4000, ..."), nor when a sentence after it goes on flying a
  route.
- VCOA (visual climb over airport) circles, around the airport or the fix
  or navaid the climb crosses ("cross CVO VOR/DME at or above 3500"),
  including airports whose only procedure is a VCOA and visual climbs
  written into the departure procedure itself ("..., or for climb in
  visual conditions: cross ...").
  A visual climb on a line of its own ("...for climb in visual
  conditions: cross ...", which may open with a runway header naming
  exactly those runways: "Rwys 13, 31,...for climb in visual conditions:
  cross ...") is for the runways whose routes end "or..."
  above it, or, when none does, for the runways the takeoff minimums
  give a visual-climb minimum ("Rwy 31, ... or 2000-2½ for climb in
  visual conditions"). One after the shared tail ("... before proceeding
  on course. Or for climb in visual conditions cross ...") is for the
  runways flying the tail that the takeoff minimums give one. Whenever
  the takeoff minimums give any runway one, a visual climb from a runway
  they give none is not drawn; the routes still are.
  A visual climb that goes on "thence..." flies the shared tail after
  it, entering where the runways' routes do; the VCOA section may write
  that tail out itself ("thence...⏎...on RZS R-185 to GOLET INT").
  A sentence after a visual climb written into a runway's route
  ("... Continue climb in DTA VORTAC holding pattern ...") goes on with the
  visual climb when the runway's own route already ends with that same leg
  and both reach the fix it is flown from; any other is not read.
  A published crossing direction joins the label where it still fits in
  ForeFlight's 22 characters (`VCOA (≥8200' SE bound)`), and a speed limit
  on the visual climb is labelled below the circle. The label stands at
  the circle's north point; a second altitude around the same circle
  stands at its south point (then east, then west), never on top of it.
- Altitude labels in plain text (ForeFlight renders neither rich text nor
  combining marks): `7000'` for "climb to," `≥7000'` for "at or above,"
  `≤7000'` for "at or below," and `at 7000'` for a mandatory altitude;
  holds read `Hold 246° RT ≥9300'` (inbound course, turns, altitude),
  or `Hold 246° RT ≥MEA/MCA` when the text gives an en-route minimum
  rather than a figure (`≥4000/MEA` for "at or above 4000 or MEA"). A
  hold printed without its pattern takes the one the text prints at that
  fix elsewhere, if all the text is read and it prints only one, else
  NASR's.
  With `--label-style fms` they take the FMS form: `A` and `B` suffixes,
  and plain digits for "climb to" and "at."
- Labels for everything a pilot programs: headings (`hdg 120°`), radials
  with their navaid (`SAU R-035`), DME terminators (`BAM 10 DME`), and
  speed limits (`≤200 KIAS until 9000'`, or just `≤200 KIAS` when the
  limit ends anywhere but at an altitude; "do not exceed 210 KIAS" and
  "maintain 210 KIAS" read alike, and either may end at a turn's
  completion). One on a hold ("Do not exceed 175 KIAS when
  climb-in-hold") stands beside the hold, and one "until crossing Ona
  Airpark on course" after a visual climb over that airport is the
  visual climb's. Fixes aren't labelled because ForeFlight's own chart
  names them. Leg lengths aren't labelled.
- Each airport's lines take one of six colors, chosen so that no two
  airports within 40 NM share a color. Where an airport draws routes for
  more than one runway group, each group's lines take their own shade of
  that color, and the lines the routes share (a shared tail, a VCOA) keep
  the color itself. Labels are drawn in the airport's color too.

**Not drawn:** takeoff minimums (ceiling/visibility and climb gradient
tables), obstacle notes, diverse vector areas (DVAs), procedures that
reference a graphic ODP instead of text ("use LUNDI DEPARTURE"), and
routes for aircraft bound for a named airway ("aircraft departing on
V-123", "for V-xx westbound departures"). A runway that flies a graphic
ODP is drawn from none of its text; an airport whose every runway does
is left out of the coverage percentage and counted on its own in the
report, since ForeFlight charts graphic ODPs itself. Text that gives no
runway a route ("Diverse departure authorized all runways.", "Rwys 8,
26, NA-Environmental.", "Diverse departure NA. Use published departure
procedures for obstacle avoidance.", or only takeoff minimums: "Rwy 14,
std with a min. climb gradient of 280 ft/NM to 3800.") has nothing to
draw either: the airport is left out of the coverage percentage, counted
on its own in the report, and gets no "ODP NOT SHOWN" label. A speed
limit printed in a runway's takeoff minimums is read only when it is the
one limit there for that runway and its line says no more than a limit
ending on the radial the route's first leg flies ("Rwy 12, do not exceed
210K until established on MSO R-163." before "climbing right turn via
heading 335 and MSO R-163 ..."); any other withholds that runway's
route, and a visual climb it may bind is withheld either way.

## How it decides what to draw

A route is drawn only when the pipeline is certain of it: its text,
and every sentence that may apply to it, parses completely, every navaid
and fix reference resolves to exactly one match in NASR, and the geometry
hits no degenerate case (a radial parallel to a course, a turn with no
defined radius, and so on). An unread sentence under a runway's header
applies to that runway's routes and VCOAs, including a VCOA for all
runways. One before the first runway header, after the last, or ending
in a colon ("When tethered balloon ... is flying:") may apply to every
departure, so nothing at that airport is drawn. The exception is a
speed limit sentence after the last of several routes ("... before
proceeding on course. Do not exceed 150 KIAS until reaching 1700
MSL."): it limits the last route whether it is meant for that route or
for all, so that route is drawn with it and the others, which it may
limit too, are not.

Some sentences change no route: they say when, or for which aircraft, a
departure may be flown, or what to heed while flying it. A closed list
of them is read, each as a whole sentence, for the runways of the header
it is written under (or, on a line of its own or in the shared tail, for
every departure), and withholds nothing: "departure NA at night" or "NA
when R-5311 active" straight after a runway header, which leaves the
route or visual climb after it drawn and never takes the runway as given
no route; "(RADAR required)" closing a route's sentence; "Procedure NA
for TACAN-only equipped aircraft."; "Pilots shall notify … prior to
flying this departure procedure."; "CAUTION: Uncontrolled airspace below
700 AGL within 4 NM of … airport."; "VCOA NA at night."; and, straight
after a visual climb over the airport, "Remain within 3 NM of … during
climb in visual conditions."; and "NOTE: Aircrews must notify ATC prior
to executing this VCOA procedure." A condition that decides which route
is flown ("When tethered balloon … is flying:") is not on the list, nor
is "Departures authorized for military rotorcraft only."

Anything less certain is never drawn; it becomes a `Finding` instead,
listed in `report.md` on the release for that cycle and filed as a
GitHub issue, grouped by failure signature so one recurring problem
across airports and cycles produces one issue. A signature seen at a
single airport has no issue of its own: all of them share one
"Single-airport findings" digest issue, with a section per signature,
and a signature that reaches a second airport moves out into its own
issue. Coverage improves cycle by cycle as those findings get fixed.

Certainty is judged one runway route at a time: each runway's route,
together with the shared tail it continues into, and each VCOA. Runways
printed under one header are judged together; when that fails, those
that fail on their own are left out, and the rest are drawn if they
still agree with one another. When some of an airport's routes are
certain and others are not, the certain ones are drawn and a label near
the airport names the rest (`ODP NOT SHOWN` over `RWY 17L/17R, VCOA`),
so a missing line is never read as a runway without an ODP. The parts
are packed into lines ForeFlight shows whole, and the label stands
within 2 NM of the airport where it is least cluttered by the airport's
lines, labels and name. An airport whose ODP text draws nothing at all
gets the label alone (`ODP NOT SHOWN`), in the first palette color, so
its empty map is never read as an airport without an ODP. A route is
never drawn in part, and the report counts airports drawn in part
separately.

This pack is an educational aid, not a tool for navigation. The published
FAA text and charts govern; always fly from those, not from this layer.

## Depiction assumptions

Every drawn shape follows the same aircraft and rendering assumptions,
used whenever the text does not otherwise constrain the geometry:

| Assumption | Value |
| --- | --- |
| Display true airspeed | 150 kt |
| Turn radius | 25° bank or standard rate, whichever is larger |
| Turn start | 400 ft above the DER (departure end of runway) |
| Sea lane | A runway between NASR's ends for the water runway (`14W`/`32W`) |
| Helipad departure | From the pad's NASR position and elevation, on the first leg's heading or straight to its fix: no DER crossing height or turn start. A first leg that turns, or that has no heading or fix, is not drawn |
| Climb gradient for altitude legs | Published minimum up to the altitude it is published to, 200 ft/NM above it or when none is published. The minimum is the lowest that standard takeoff minimums require of any aircraft ("Cat A/B std with …, Cat C/D std with …"); with no standard minimum, the lowest that a ceiling and visibility require ("1500-3 with a min. climb of 310 ft/NM to 4000 or 2500-3 for VCOA"). One given only for a visual climb, or alongside plain standard minimums, is not used |
| Track printed instead of a heading ("track hdg 160°", "depart on a track of 050") | Flown as the heading: the planview draws no wind drift |
| Climb naming no heading or route ("climb to 1200 before turning left") | Straight out along the runway's course while every earlier leg has held it; refused anywhere else |
| Direct to a fix on the runway's course | Straight on from the turn start, with no turn, when the route so far runs within 0.01 NM of the line from the DER to the fix |
| Altitude on a radial the climb reaches beyond the next fix along it | Reached at that fix, where the route holds or goes on along the radial |
| Intercept heading not printed ("climbing left turn to intercept PUB R-274") | 45° to the radial, on the side of it the turn leaves the aircraft: the optimum angle FAA Order 8260.3F ¶13-3-3b(2) takes "when a heading is not defined" (minimum 15°, optimum 30°–45°). Not drawn if the turn onto it exceeds 270°, or differs by more than 45° from the turn onto the radial's course |
| Turn rolling out close beside the radial to intercept | Within 0.5 NM of it: roll out on the radial's course, then converge on the radial at 20° |
| Route on a radial's course beside the radial | Joined from within 0.5 NM of it or within half-scale deflection (5° from the navaid, at most 2 NM), at which a pilot counts as established on a course; more than 0.5 NM off, converging on it at 20° |
| Printed heading already on its radial | Joined when a runway's route has rolled out within half-scale of the radial on a heading within 15° of it, else within 0.5 NM and 3° of it |
| Radial sense not printed, flown to an altitude | Within 60° of the printed heading, else of a runway route's course, or 60°–120° into its stated turn (all routes into a shared tail agreeing); a turn to intercept it takes it so only from within 0.5 NM and 3° of the radial |
| Intercept with no turn printed ("then intercept CVV R-014") | Only from within 0.5 NM and 3° of the radial: the shorter turn onto its course, at most 60° |
| Course printed as a compass direction ("before proceeding northbound") | The direction's true bearing, turned onto the shorter way unless the side is printed; no stub for two directions ("west or northwest") |
| Fix where a radial leg ends | Reached within 0.5 NM abeam of it, the half-scale deflection, or within 0.5 NM of it when the text names it as the DME distance the leg ends at, which NASR may place it a little off ("to TOMBS INT/FHU 12.76 DME"); a hold or sector branch there sets out from the fix itself, joined to it by a line from where the radial ends |
| Airway direction of flight ("westbound on V326") | The one way along the airway from the fix whose first segment lies within 67.5° of the direction, read as magnetic at the airport |
| Heading to intercept an airway | Its first crossing of the airway within 30 NM after the turn, at 15° or more |
| Radial along an airway | Within 2° of the airway's course from the navaid |
| Hold leg length | 1 minute (1.5 minutes above 14,000 ft; 1 minute to an unstated MEA, MCA or MOCA) |
| VCOA circle | 2 NM schematic radius |
| Heading-range wedge | 1 NM schematic radius from the turn start, or 0.3 NM beyond where the widest turn onto a limiting heading ends |
| Wedge edges | Turn off the arriving course at the standard turn radius, like every other turn: the published way, else the way that passes only through headings inside the range where just one does, else the shorter |
| Shared heading-range wedge | Turn starts within 1.5 NM of each other |
| Sector-branch wedge | 1 NM schematic radius from the fix, its edges straight out from it |
| Wedge label clearance | Labels sized for about 20 NM across an iPad screen |
| Runway-group shades | Same perceived lightness as the airport's color; hue within 15° of it and at most a third of the way to a comparably vivid palette color; chroma down to 60% from four groups on |
| Magnetic headings | Airport's variation of record (WMM if unpublished) |
| Magnetic radials, and bearings and courses from or to a navaid | Referenced navaid's own station declination: its magnetic variation of record, which FAA Order 8260.19J ¶2-5-3g(1)(a) applies to the tracks and courses of a ground-based navaid |

## Data sources

- FAA d-TPP Takeoff Minimums PDFs and metafile
  ([aeronav.faa.gov/d-tpp](https://aeronav.faa.gov/d-tpp/)) for the
  procedure text.
- FAA NASR 28-day subscription CSV — APT (airports, seaplane bases and
  heliports, with their runways, sea lanes and helipads), NAV (navaids),
  FIX (fixes), HPF (holding patterns), and AWY (airways) — for
  identifiers, positions, magnetic variation, and airway MEAs.
- FAA Orders 8260.3G (TERPS), 8260.19J and 8260.46K, and Instrument
  Flight Procedures Information Bulletin (IFP IB / IAC) 7, for the
  construction rules a textual ODP follows. The intercept-angle rule
  quoted under Depiction assumptions comes from the previous edition,
  8260.3F ¶13-3-3b(2).

FAA aeronautical data is in the public domain.

## Building locally

```sh
pyenv virtualenv 3.15.2 odp
pyenv activate odp
pip install -r requirements-dev.txt
brew install poppler
```

```sh
# Resolve and print the current and next NASR cycle
python generate_odp_kml.py --print-cycles

# Build a KML for a couple of airports only, skipping the pack wrapper
python generate_odp_kml.py --airports TPH,ALB --kml-only

# Full nationwide build (writes "Textual ODPs.zip" and report.json/.md)
python generate_odp_kml.py -v

# Also dump each airport's normalized sections (input to draft_golden.py)
python generate_odp_kml.py --dump-sections sections.json
```

Run the test suite and linter before committing:

```sh
pytest
ruff check --fix . && ruff format .
```

## Release automation

`.github/workflows/build-pack.yml` polls the FAA daily. The currently
effective NASR cycle is published as the `latest` GitHub release; the
upcoming cycle, once its data is available, is published as a prerelease
and promoted to `latest` on its effective date. The workflow keeps the six
most recent cycle releases and prunes older ones, and syncs findings from
the current cycle's build into GitHub issues. When that build's coverage
falls more than two points below the previous cycle's release, it also
opens (or updates) one `odp-coverage` issue; the release still goes out.

GitHub disables a scheduled workflow after 60 days with no repository
activity — push a commit (or run it manually) if releases stop appearing.

## Comparing builds

`tools/compare_builds.py` checks a grammar or geometry change against every
airport in a cycle, not just the fixtures. It snapshots each airport's
outcome (drawn whole, drawn in part, charted DPs only, no route, or not
drawn), its findings and a digest of its shapes, then names every
airport gained, lost or redrawn between two snapshots:

```sh
python tools/compare_builds.py snapshot --cycle 2026-09-03 --out before.json
# ... change the code ...
python tools/compare_builds.py snapshot --cycle 2026-09-03 --out after.json
python tools/compare_builds.py diff before.json after.json --state CO
```

It reuses the build's `data_cache` and is never imported by, or run as part
of, the build.

## Golden set drafting

`tools/draft_golden.py` is an offline aid for drafting golden-fixture ASTs
from real ODP text, using the Claude API (`ANTHROPIC_API_KEY` required;
`pip install -r requirements-tools.txt`). It drafts a parse for each
airport's section and checks it mechanically, but every draft is reviewed
by a human before it becomes a fixture in `tests/fixtures/golden/`. The
test suite then requires the grammar to parse each fixture's text to exactly
its reviewed AST, or to refuse it. The tool is never imported by, or run as
part of, the build.

## License

[Unlicense](UNLICENSE) — public domain. Provided as-is, with no warranty;
verify any procedure against current FAA publications before using it for
navigation.
