#!/bin/bash

nvidia-smi \
    --query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total \
    --format=csv,noheader,nounits |
    awk -F ',' '{
	printf "GPU %d%% | %d C | VRAM %.0f%%\n",
	    $1, $2, $3 / $4 * 100
    }'
