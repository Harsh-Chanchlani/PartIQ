# Board header layouts (Pin map view)

One file per controller id in `components.json`. They only describe the **physical** order of the header pins and
the labels printed on the board; what each pin can do (forbidden, strapping, input-only, ADC2, PWM, I2C) comes from
the catalogue, the same tables the pin assigner reads.

```yaml
board: arduino_uno_r3          # catalogue id
name: Arduino Uno R3
source: where the order comes from
verified: false                # true only after someone checked it against the board
headers:
  - id: digital_high
    label: Digital 8–13
    side: top                  # top | bottom | left | right (left/right are drawn top-to-bottom)
    pins:
      - D8                     # label printed on the board = catalogue pin name
      - {label: "~9", pin: D9} # printed label differs from the catalogue name
      - {label: SDA, alias_of: A4}  # a second header position wired to the same pin
      - {label: NC}            # a position with no pin
```

A pin in the catalogue that is not on any header is listed under "Not on the headers". A controller without a file
gets a generic two-row header in catalogue order.
