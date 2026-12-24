# Auto-generated offline Gnuplot report script by qa/report_gen.py
set terminal pngcairo size 1600,950 noenhanced font 'Sans,11' background rgb '#0b1120'
set output 'report_run_28_gnuplot.png'
set border 3 lc rgb '#475569'
set key textcolor rgb '#e2e8f0'
set tics nomirror tc rgb '#cbd5e1' font 'Sans,9.5'
set title tc rgb '#f8fafc' font 'Sans,11.5'
set xlabel tc rgb '#cbd5e1' font 'Sans,10'
set ylabel tc rgb '#cbd5e1' font 'Sans,10'

$STATUS << EOD
2 "PASS" 18 0x22c55e "18 (95%)"
1 "FAIL" 1 0xef4444 "1 (5%)"
0 "SKIP" 0 0xf59e0b "0 (0%)"
EOD

$DURATIONS << EOD
11 "themes" 115.5990 0x22c55e
10 "polyglot_matrix" 54.2600 0x22c55e
9 "backend_and_matrix" 52.0570 0x22c55e
8 "resolutions_and_ocr" 42.6400 0xef4444
7 "sessions_and_resilience" 25.1530 0x22c55e
6 "lsp_and_editor" 24.2840 0x22c55e
5 "hpc_execution" 22.5490 0x22c55e
4 "hpc_tools_and_patching" 20.1140 0x22c55e
3 "all_dialogs" 15.9260 0x22c55e
2 "git_vcs" 15.8610 0x22c55e
1 "catchpoints_and_timepoints" 13.9150 0x22c55e
0 "caliper_reports" 13.1760 0x22c55e
EOD

$TREND << EOD
0 "#1" 100.0
1 "#2" 100.0
2 "#3" 100.0
3 "#4" 100.0
4 "#5" 100.0
5 "#6" 100.0
6 "#9" 100.0
7 "#10" 100.0
8 "#12" 0.0
9 "#14" 100.0
10 "#15" 100.0
11 "#18" 100.0
12 "#23" 92.9
13 "#24" 92.9
14 "#25" 92.9
15 "#26" 100.0
16 "#27" 80.0
17 "#28" 94.7
EOD

set multiplot
set label 901 "GridLock QA Report - Run #28 | Suite: gui_e2e" at screen 0.50, 0.968 center tc rgb "#f8fafc" font "Sans,15"
set label 902 "Pass Rate: 94.7% | PASS: 18 FAIL: 1 SKIP: 0 | Duration: 483.58s | Regressions: 1 | Fixed: 3 | (10 dry-runs excluded)" at screen 0.50, 0.934 center tc rgb "#94a3b8" font "Sans,10"

# Panel 1 (Top-Left): Horizontal Status Breakdown
set origin 0.02, 0.49
set size 0.43, 0.40
set lmargin 10
set rmargin 6
set tmargin 3
set bmargin 4
set title "Status Breakdown (Count & Share)" tc rgb "#f8fafc" font "Sans,11.5"
set style fill solid 0.88 border lc rgb '#0f172a'
unset grid
set grid xtics lc rgb '#1e293b' lw 1 dt 2
set xrange [0:25.56]
set yrange [-0.65:2.65]
set xlabel 'Test Cases' tc rgb '#cbd5e1' font 'Sans,10'
unset ylabel
set xtics tc rgb '#cbd5e1' font 'Sans,9.5'
set ytics tc rgb '#e2e8f0' font 'Sans,10'
unset key
plot $STATUS using ($3/2.0):1:($3/2.0):(0.30):4:ytic(2) with boxxyerror lc rgb variable notitle, \
     $STATUS using ($3):1:(sprintf(' %s', stringcolumn(5))) with labels left offset 0.5,0 tc rgb '#e2e8f0' font 'Sans,10' notitle
unset label 901
unset label 902

# Panel 2 (Top-Right): Horizontal Duration Bars (slowest at top)
set origin 0.47, 0.49
set size 0.51, 0.40
set lmargin 24
set rmargin 6
set tmargin 3
set bmargin 4
set title "Test Case Duration (seconds, slowest first)" tc rgb "#f8fafc" font "Sans,11.5"
set grid xtics lc rgb '#1e293b' lw 1 dt 2
set xrange [0:145.6547]
set yrange [-0.65:11.65]
set xlabel 'Duration (seconds)' tc rgb '#cbd5e1' font 'Sans,10'
unset ylabel
set xtics tc rgb '#cbd5e1' font 'Sans,9.5'
set ytics tc rgb '#e2e8f0' font 'Sans,9.5'
plot $DURATIONS using ($3/2.0):1:($3/2.0):(0.32):4:ytic(2) with boxxyerror lc rgb variable notitle, \
     $DURATIONS using ($3):1:(sprintf(' %.2fs', $3)) with labels left offset 0.5,0 tc rgb '#e2e8f0' font 'Sans,9.5' notitle

# Panel 3 (Bottom Full-Width): Historical Pass-Rate Trend
set origin 0.02, 0.03
set size 0.96, 0.42
set lmargin 10
set rmargin 4
set tmargin 3
set bmargin 4.5
set title "Historical Pass-Rate Trend (%) (10 dry-runs excluded)" tc rgb "#f8fafc" font "Sans,11.5"
unset grid
set grid ytics lc rgb '#1e293b' lw 1 dt 2
set xlabel 'Run ID' tc rgb '#cbd5e1' font 'Sans,10'
set ylabel 'Pass Rate (%)' tc rgb '#cbd5e1' font 'Sans,10'
set xtics norotate center tc rgb '#cbd5e1' font 'Sans,9.5'
set ytics 0,25,100 tc rgb '#cbd5e1' font 'Sans,9.5'
set xrange [-0.5:17.5]
set yrange [0:115]
plot $TREND using 1:3:xtic(2) with linespoints lw 2.5 pt 7 ps 1.4 lc rgb '#38bdf8' notitle, \
     $TREND using 1:3:(sprintf('%.0f%%', $3)) with labels offset 0,1.0 tc rgb '#e2e8f0' font 'Sans,9.5' notitle

unset multiplot
unset output
