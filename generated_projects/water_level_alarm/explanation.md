This project warns you when a tank is running low. An ultrasonic sensor above the tank measures the distance to the water, and the controller sounds a buzzer and lights an LED when the water is too far away.

Why each part is needed:
- The controller times the sensor's echo and decides when to raise the alarm.
- The ultrasonic sensor measures the distance down to the water surface.
- The buzzer and LED are the alarm you hear and see.
- The resistor limits the current through the LED.

Build steps:
1. Unplug all power.
2. Place the parts on the breadboard.
3. Wire all grounds together.
4. Wire the signals: trigger, echo, buzzer and LED pins as listed in the wiring table.
5. Wire power to the sensor.
6. Upload the sketch and open Serial Monitor.
7. Test with the tank full and low, then set the alarm distance.

Some checks could not be confirmed because the catalogue is missing data, so check the buzzer and sensor ratings before powering up.

## Simulation notes

- This Wokwi diagram simulates the firmware and logic only. It is not a full simulation of the real hardware: voltages, currents, the pump supply and the MOSFET are not modelled.
- US1 HC-SR04 ultrasonic sensor: Click the sensor during simulation to set the distance
- BZ1 Active buzzer 5 V is shown as a SUBSTITUTE (wokwi-buzzer): Wokwi's buzzer is driven by a tone; a steady HIGH from this active-buzzer sketch may be silent in simulation (the real active buzzer beeps)
