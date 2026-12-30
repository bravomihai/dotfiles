#!/bin/sh
# An empty rofi mode that refuses typed text, so Enter without a match does nothing (see config.rasi).
printf '\0no-custom\037true\n'
