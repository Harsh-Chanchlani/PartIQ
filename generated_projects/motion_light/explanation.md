This project turns a light on when someone moves nearby and off again after a while with no motion.

Why each part is needed:
- The controller watches the motion sensor and times how long the light stays on.
- The PIR motion sensor detects movement and sends a signal to the controller.
- The LED is the light, and its resistor limits the current through it.

Build steps:
1. Unplug all power.
2. Place the parts on the breadboard.
3. Wire all grounds together.
4. Wire the signals: sensor output to the input pin, LED resistor to the output pin.
5. Wire power to the motion sensor.
6. Upload the sketch and open Serial Monitor.
7. Test by walking past the sensor; give it about a minute to settle after power-up.

Some checks could not be confirmed because the catalogue is missing data.

## Simulation notes

- This Wokwi diagram simulates the firmware and logic only. It is not a full simulation of the real hardware: voltages, currents, the pump supply and the MOSFET are not modelled.
- PIR1 HC-SR501 PIR sensor: Click the sensor during simulation to trigger motion
