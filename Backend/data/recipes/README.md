# Interface recipes (Mode B)

One file per catalogue `interface`. A recipe says how to wire a part with that interface to the controller.
Mode B expands it into the same role/connection format as `data/projects/*.yaml`, and `circuit.py` resolves it.

- `self` is the part chosen for the capability. `controller` is the controller. Other names are the extra `parts`.
- Endpoints are `role.PIN` (a `Pin.name` in components.json) or controller tokens:
  `@ADC @DIN @DOUT @PWM @SDA @SCL @VLOGIC @5V @GND`.
- Part pins may offer choices: `self.AOUT|AO|OUT` uses the first name the part lists (modules name the same pin
  differently). A trailing `?` marks a pin some parts of the interface lack (`"self.STBY?"`, quoted in YAML): the wire
  is left out for them. An optional pin cannot be wired to a controller signal token.
- `@VSUPPLY` becomes the first rail in `supply_rails` (`vlogic`, `5v`) that is inside the part's catalogue supply range.
  If the range is unknown, the first rail is used and the part gets a warning.
- Net placeholders: `{ID}` is the role id in capitals, and `{VCC}` is the supply net (`VCC_LOGIC` or `VCC_5V`).
  Other net names (`GND`, `SDA`, `SCL`, `VCC_5V` …) are shared by every part.
- `parts` entries: `component:` (a catalogue id) or `category:` (cheapest Tier A part, filtered by `require:` bool/number specs).
  - Also: `ref_prefix:`, `when: logic_3v3|logic_5v`, `optional_if: <part>_has_<spec>`, `include_if: inductive`,
    `shared: true` (one per design), `drives: self`.
- `level_shifted`: logic conditions under which the recipe already shifts the signal level (e.g. the ultrasonic ECHO divider).

A pin, rail or part the catalogue does not have is never guessed. That wire becomes UNRESOLVED and the design NEEDS_HUMAN_REVIEW.
