This design watches a plant: it measures how wet the soil is, the air temperature and humidity, and the light level, and the controller can share the readings over Wi-Fi.

Why each part is needed:
- The controller reads every sensor and runs the Wi-Fi connection.
- The soil moisture sensor gives an analog reading of how dry the soil is.
- The temperature/humidity sensor and the light sensor share the controller's I2C bus, each on its own address.

Some checks could not be confirmed because the catalogue is missing ratings, so check the datasheets before powering up.

Firmware is not generated for this kind of design yet, so you will need to write the sketch yourself.
