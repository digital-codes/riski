#!/usr/bin/bash
for i in *.md; do pandoc --pdf-engine=xelatex -V mainfont="DejaVu Sans" -V monofont="DejaVu Sans" $i -t pdf -o `basename $i .md`.pdf; done 
