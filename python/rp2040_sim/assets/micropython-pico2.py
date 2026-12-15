from machine import Pin
import time

led = Pin(25, Pin.OUT)
for count in range(4):
    led.value(count & 1)
    print("Pico 2 Python", count)
    time.sleep_ms(100)
