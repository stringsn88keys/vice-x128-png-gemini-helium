10 rem c128 basic 7.0 multicolor bitmap rs-232 command receiver
20 b=8
30 graphic 3,1:color 4,1:color 0,1
40 open 2,2,0,chr$(b)+chr$(0)
50 for i=1 to 150:next i
60 print#2,"r";
70 l$=""
80 get#2,a$:if a$="" then 80
90 if a$=chr$(10) then 80
100 if a$=chr$(13) then 120
110 l$=l$+a$:goto 80
120 if l$="" then 190
130 c$=left$(l$,1)
140 if c$="d" then gosub 300
150 if c$="b" then gosub 400
160 if c$="c" then gosub 500
170 if c$="g" then graphic 3,1
180 if c$="e" then 600
190 print#2,"k";
200 goto 70
300 s=val(mid$(l$,6))
310 p1=instr(l$,","):x1=val(mid$(l$,p1+1))
320 p2=instr(l$,",",p1+1):y1=val(mid$(l$,p2+1))
330 pt=instr(l$,"t",p2+1)
340 if pt=0 then draw s,x1,y1:return
350 x2=val(mid$(l$,pt+2))
360 p3=instr(l$,",",pt+2):y2=val(mid$(l$,p3+1))
370 draw s,x1,y1 to x2,y2
380 return
400 s=val(mid$(l$,5))
410 p1=instr(l$,","):x1=val(mid$(l$,p1+1))
420 p2=instr(l$,",",p1+1):y1=val(mid$(l$,p2+1))
430 p3=instr(l$,",",p2+1):x2=val(mid$(l$,p3+1))
440 p4=instr(l$,",",p3+1):y2=val(mid$(l$,p4+1))
450 box s,x1,y1,x2,y2,,1
460 return
500 s=val(mid$(l$,7))
510 p1=instr(l$,","):c=val(mid$(l$,p1+1))
520 color s,c
530 return
600 print#2,"k";
610 for i=1 to 300:next i
620 close 2
900 goto 900
