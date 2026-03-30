#!/bin/bash

ps -gauxww | grep [j]ukebox_server.py > /dev/null 2>&1
if [ $? -eq 1 ]
then
  nohup /home/pi/rpi_jukebox/.venv/bin/python -u /home/pi/rpi_jukebox/jukebox_server.py -c /home/pi/rpi_jukebox/rpi_jukebox.config >> /home/pi/rpi_jukebox/jukebox.log 2>&1 &
fi