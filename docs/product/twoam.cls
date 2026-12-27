% House style for 2AM Logic product literature. Build with build.py (XeLaTeX).
\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{twoam}[2026/12/27 2AM Logic product literature]
\LoadClass[10pt,letterpaper]{article}
\RequirePackage{fontspec}
\IfFontExistsTF{Helvetica Neue}{\setmainfont{Helvetica Neue}[BoldFont=* Bold,ItalicFont=* Italic,BoldItalicFont=* Bold Italic]}%
  {\IfFontExistsTF{TeX Gyre Heros}{\setmainfont{TeX Gyre Heros}}{\setmainfont{Latin Modern Sans}}}
\IfFontExistsTF{Menlo}{\setmonofont{Menlo}[Scale=0.82]}{\setmonofont{Latin Modern Mono}[Scale=0.9]}
\RequirePackage[letterpaper,top=0.95in,bottom=0.8in,left=0.8in,right=0.8in,headheight=26pt,headsep=14pt]{geometry}
\RequirePackage{parskip,enumitem,multicol,xcolor,graphicx,array,booktabs,tabularx,longtable,colortbl,fancyhdr,lastpage,needspace,listings,amssymb}
\RequirePackage{tikz}
\usetikzlibrary{arrows.meta,positioning,calc,fit}
% schematic symbols: \caps{x}{y}{label} hangs a capacitor to ground, \resh{x}{y}{label} is a 1.2 cm horizontal resistor
\newcommand{\gnd}[2]{\draw (#1,#2)--++(0,-0.12);\draw[thick] (#1-0.2,#2-0.12)--++(0.4,0) (#1-0.12,#2-0.2)--++(0.24,0) (#1-0.05,#2-0.28)--++(0.1,0);}
\newcommand{\rail}[3]{\draw (#1,#2)--++(0,0.18);\draw[thick] (#1-0.2,#2+0.18)--++(0.4,0);\node[above,inner sep=2pt] at (#1,#2+0.18) {#3};}
\newcommand{\caps}[3]{\draw (#1,#2)--++(0,-0.45);\draw[thick] (#1-0.22,#2-0.45)--++(0.44,0) (#1-0.22,#2-0.57)--++(0.44,0);\draw (#1,#2-0.57)--++(0,-0.4);\gnd{#1}{#2-0.97}\node[right,align=left,inner sep=1pt] at (#1+0.27,#2-0.51) {#3};}
\newcommand{\resh}[3]{\draw (#1,#2)--++(0.3,0) (#1+0.9,#2)--++(0.3,0);\draw[fill=white] (#1+0.3,#2-0.1) rectangle ++(0.6,0.2);\node[above,inner sep=2pt] at (#1+0.6,#2+0.09) {#3};}
\newcommand{\resv}[3]{\draw (#1,#2)--++(0,0.2) (#1,#2+0.75)--++(0,0.15);\draw[fill=white] (#1-0.1,#2+0.2) rectangle ++(0.2,0.55);\node[right,inner sep=1pt] at (#1+0.15,#2+0.47) {#3};}
\setlist{nosep,leftmargin=1.3em,itemsep=2.5pt}
\setlist[itemize,1]{label=\textcolor{orange}{\footnotesize$\blacksquare$}}
\setlist[itemize,2]{label=\textcolor{muted}{--}}
\definecolor{night}{HTML}{0B0E13}
\definecolor{panel}{HTML}{161B24}
\definecolor{ink}{HTML}{1B1F26}
\definecolor{muted}{HTML}{68717D}
\definecolor{orange}{HTML}{CC7D1A}   % neon-orange-dim: the light-background accent
\definecolor{teal}{HTML}{1D7F86}
\definecolor{neon}{HTML}{FFA028}
\definecolor{cyan}{HTML}{3EE0E8}
\definecolor{zebra}{HTML}{F4F6F8}
\definecolor{hair}{HTML}{CBD2DA}
\color{ink}
\newcommand{\docpart}{2AMPE4}
\newcommand{\dockind}{Datasheet}
\newcommand{\docnum}{}
\newcommand{\docrev}{0.1}
\newcommand{\docdate}{December 2026}
\newcommand{\docstatus}{PRODUCT PREVIEW}
\RequirePackage{titlesec}
\titleformat{\section}{\Needspace{9\baselineskip}\Large\bfseries\color{ink}}{\textcolor{orange}{\thesection}}{0.6em}{}[\vspace{-0.55em}{\color{orange}\rule{\linewidth}{1.2pt}}]
\titleformat{\subsection}{\Needspace{5\baselineskip}\large\bfseries\color{ink}}{\textcolor{orange}{\thesubsection}}{0.6em}{}
\titleformat{\subsubsection}{\normalsize\bfseries\color{teal}}{}{0em}{}
\titlespacing*{\section}{0pt}{1.3em}{0.5em}
\titlespacing*{\subsection}{0pt}{1em}{0.25em}
\titlespacing*{\subsubsection}{0pt}{0.7em}{0.1em}
\pagestyle{fancy}\fancyhf{}
\renewcommand{\headrulewidth}{0pt}
\fancyhead[L]{\small\bfseries\docpart\\[-1pt]\normalfont\footnotesize\color{muted}\docnum\ $\cdot$ Rev \docrev\ $\cdot$ \docdate}
\fancyhead[R]{\small\bfseries\textcolor{orange}{2AM LOGIC}\\[-1pt]\normalfont\footnotesize\color{muted}\docstatus}
\fancyfoot[L]{\footnotesize\color{muted}\dockind}
\fancyfoot[R]{\footnotesize\color{muted}\thepage\ of \pageref{LastPage}}
\fancypagestyle{cover}{\fancyhead{}}
\renewcommand{\arraystretch}{1.22}
\setlength{\tabcolsep}{5pt}
\arrayrulecolor{hair}
\newcolumntype{Y}{>{\raggedright\arraybackslash}X}
\newcolumntype{Z}{>{\centering\arraybackslash}X}
\newcommand{\hd}{\rowcolor{panel}}
\newcommand{\hc}[1]{\textcolor{white}{\bfseries\footnotesize #1}}
\newcommand{\tabletitle}[1]{\par\medskip\noindent{\small\bfseries\color{ink}#1}\par\nopagebreak\smallskip}
% a figure and its caption in one unbreakable block
\newenvironment{figblock}{\par\medskip\noindent\begin{minipage}{\textwidth}\setlength{\parskip}{0pt}}{\end{minipage}\par\medskip}
\setcounter{tocdepth}{2}
\newcommand{\figtitle}[1]{\par\smallskip{\centering\small\bfseries\color{ink}#1\par}\medskip}
\newcommand{\tbd}{\textcolor{muted}{TBD}}
\newcommand{\sig}[1]{\texttt{#1}}
\RequirePackage[most]{tcolorbox}
\newtcolorbox{disclaimer}{enhanced,colback=white,colframe=muted,boxrule=0.6pt,sharp corners,left=10pt,right=10pt,top=7pt,bottom=7pt,
  fontupper=\footnotesize,before upper={\textbf{Disclaimer.}\ }}
\newtcolorbox{note}[1][Note]{enhanced,breakable,colback=zebra,boxrule=0pt,frame hidden,sharp corners,borderline west={3pt}{0pt}{orange},
  left=10pt,right=8pt,top=5pt,bottom=5pt,before upper={\textbf{\textcolor{orange}{#1.}}\ },before skip=8pt,after skip=8pt}
\lstdefinelanguage{pe}{morecomment=[l]{;},morekeywords={NOP,LDI,MOV,ADD,SUB,AND,OR,XOR,SHF,IN,OUT,WAIT,JMP,BZ,BNZ,HALT,WCTL,RCTL}}
\lstset{basicstyle=\ttfamily\footnotesize,backgroundcolor=\color{zebra},frame=leftline,framerule=2pt,rulecolor=\color{teal},xleftmargin=8pt,
  framesep=6pt,columns=fullflexible,keepspaces=true,commentstyle=\color{muted},keywordstyle=\color{teal}\bfseries,showstringspaces=false,aboveskip=7pt,belowskip=7pt}
\RequirePackage[hidelinks]{hyperref}
\hypersetup{colorlinks=true,linkcolor=ink,urlcolor=teal}
\newcommand{\cover}[2]{\thispagestyle{cover}%
  \begin{tikzpicture}[remember picture,overlay]
    \fill[night] (current page.north west) rectangle ([yshift=-1.72in]current page.north east);
    \fill[neon] ([yshift=-1.72in]current page.north west) rectangle ([yshift=-1.76in]current page.north east);
    \node[anchor=north east] at ([xshift=-0.55in,yshift=-0.12in]current page.north east) {\includegraphics[height=1.48in]{img/owl.jpg}};
    \node[anchor=north west,align=left,text=white,inner sep=0] at ([xshift=0.8in,yshift=-0.36in]current page.north west)
      {\textcolor{neon}{\bfseries 2AM LOGIC}\quad\textcolor{cyan}{\footnotesize\docstatus}\\[7pt]{\fontsize{23}{26}\selectfont\bfseries #1}\\[6pt]{\large #2}\\[5pt]
       \textcolor{hair}{\footnotesize\docnum\ $\cdot$ Rev \docrev\ $\cdot$ \docdate}};
  \end{tikzpicture}\vspace*{0.86in}}
