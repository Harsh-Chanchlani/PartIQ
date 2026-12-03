This project waters a plant automatically. The soil moisture sensor tells the controller how dry the soil is, and the controller switches the pump on through the MOSFET when the soil is dry.

Why each part is needed:
- The controller reads the sensor, decides when to water and runs the status page over Wi-Fi.
- The soil moisture sensor gives an analog reading that rises as the soil dries.
- The MOSFET lets the small controller pin switch the much bigger pump current.
- The gate resistor and pull-down resistor keep the MOSFET under control and the pump off while the board starts.
- The diode protects the MOSFET from the voltage spike the pump motor makes when it switches off.
- The power supply runs the pump separately from the controller.

Build steps:
1. Unplug all power.
2. Place the parts on the breadboard.
3. Wire all grounds together first, including the pump supply ground.
4. Wire the signals: sensor output to the analog pin, control pin to the gate resistor.
5. Wire power: sensor to the controller's logic power pin, pump to the supply through the MOSFET, diode across the pump with the band towards the pump's + wire.
6. Upload the sketch and open Serial Monitor.
7. Test with the sensor in dry and wet soil, then calibrate the thresholds.

Some checks could not be confirmed because the catalogue is missing data, so double-check the pump and sensor ratings before powering up.

## Simulation notes

- This Wokwi diagram simulates the firmware and logic only. It is not a full simulation of the real hardware: voltages, currents, the pump supply and the MOSFET are not modelled.
- S1 Capacitive soil moisture sensor v1.2 is shown as a SUBSTITUTE (wokwi-potentiometer): Turn the knob to simulate soil moisture (left = wet, right = dry)
- M1 Mini submersible pump 3–6 V is shown as a SUBSTITUTE (wokwi-led): LED lights when the pump would run. Driven directly from the control pin through a 220 ohm resistor
- Q1 IRLZ44N logic-level MOSFET: Not simulated: LED stands in for the switched pump
- R2 10 kΩ resistor (MOSFET gate): Not simulated: the gate pull-down only matters for the real MOSFET
- D1 1N4007 rectifier diode: Not simulated
- PS1 5 V 2 A adapter / USB power supply: Not simulated: board powered from USB
