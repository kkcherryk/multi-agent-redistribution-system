// Moving background of the sign-in pages: thin waves, dotted pickup routes, food icons and glowing dots.
(function () {
  const auth = document.getElementById("auth");
  if (!auth) return;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.id = "auth-bg"; svg.setAttribute("aria-hidden", "true"); document.body.append(svg);
  const still = matchMedia("(prefers-reduced-motion:reduce)").matches;
  const shown = () => !auth.classList.contains("hidden");
  let W, H, lines = [], running = false;
  const ICON={tag:'<path d="M3 12.5 12.5 3H20a1 1 0 0 1 1 1v7.500L11.500 21a1.400 1.400 0 0 1-2 0L3 14.500a1.400 1.400 0 0 1 0-2z"/><circle cx="16.500" cy="7.500" r="1.500"/>',
  leg:'<path d="M9.500 14.500c-2-3 .5-9 5-10.700 3.500-1.300 6.800 2 5.500 5.500-1.700 4.500-7.500 7.200-10.500 5.200z"/><path d="m9.500 14.500-3.300 3.300a1.900 1.900 0 1 0-2.200 2.200 1.900 1.900 0 1 0 2.700.2l3.500-3.500"/>',
  bowl:'<path d="M3.500 11h17a8.500 8.500 0 0 1-17 0zM8.500 20h7"/><path fill="none" d="M9 7.500c0-1.600 1.200-1.600 1.200-3.200M13.800 7.500c0-1.600 1.200-1.600 1.200-3.200"/>',
  leaf:'<path d="M20 4C10 4 4.500 8.500 5 16.500 13 18.500 20 13 20 4z"/><path fill="none" d="M4 20.500C7 15 10.500 11.500 15 9"/>',
  truck:'<path d="M2.500 6.500h11v10h-11zM13.500 10h4l3 3.200v3.300h-7"/><circle cx="6.500" cy="17.500" r="1.800"/><circle cx="17" cy="17.500" r="1.800"/>',
  pin:'<path d="M12 21.500c4.500-4.700 7-8.300 7-11.700a7 7 0 1 0-14 0c0 3.400 2.500 7 7 11.700z"/><circle cx="12" cy="9.800" r="2.500"/>'};
  const icon=(n,c,x,y,s,d)=>`<g class="${c}" transform="translate(${x*W} ${y*H})"><circle r="${s*1.25}" fill="url(#ab-gl-${c})"/><g class="ab-float" style="animation-delay:-${d}s"><g class="ab-icon" transform="scale(${s/24*1.35}) translate(-12 -12)">${ICON[n]}</g></g></g>`;
  const node=(c,x,y,r,d)=>`<g class="${c}"><circle cx="${x*W}" cy="${y*H}" r="${r*2.8}" fill="url(#ab-gl-${c})"/><circle class="ab-pulse" style="animation-delay:-${d}s" cx="${x*W}" cy="${y*H}" r="${r}"/><circle class="ab-fillc" cx="${x*W}" cy="${y*H}" r="${r}"/></g>`;
  const route=(c,a,q,b,t)=>{const p=`M${a[0]*W} ${a[1]*H}Q${q[0]*W} ${q[1]*H} ${b[0]*W} ${b[1]*H}`;return `<g class="${c}"><path class="ab-route" d="${p}"/>${still?"":`<circle class="ab-fillc" r="5"><animateMotion dur="${t}s" repeatCount="indefinite" path="${p}" keyPoints="0;1;1" keyTimes="0;.8;1" calcMode="spline" keySplines=".4 0 .4 1;0 0 1 1"/><animate attributeName="opacity" dur="${t}s" repeatCount="indefinite" values="0;1;1;0;0" keyTimes="0;.08;.74;.82;1"/></circle>`}</g>`};
  const dot=(c,x,y,r,o,d)=>`<circle class="${c} ab-fillc ab-float" style="animation-delay:-${d}s" cx="${x*W}" cy="${y*H}" r="${r}" opacity="${o}"/>`;
  const ring=(c,x,y,r,d)=>`<circle class="${c} ab-ring ab-float" style="animation-delay:-${d}s" cx="${x*W}" cy="${y*H}" r="${r}"/>`;
  const spark=(x,y,s,col,d)=>`<path class="ab-spark" style="animation-delay:-${d}s" fill="${col}" d="M${x*W} ${y*H-s}q${s*.14} ${s*.86} ${s} ${s}q${-s*.86} ${s*.14} ${-s} ${s}q${-s*.14} ${-s*.86} ${-s} ${-s}q${s*.86} ${-s*.14} ${s} ${-s}z"/>`;
  function build(){W=innerWidth;H=innerHeight;svg.setAttribute("viewBox",`0 0 ${W} ${H}`);const m=W<700,s=m?20:30,g=(c,h)=>`<radialGradient id="ab-gl-${c}"><stop stop-color="${h}" stop-opacity=".3"/><stop offset="1" stop-color="${h}" stop-opacity="0"/></radialGradient>`;
  let o=`<defs>${g("or","#f58a2e")}${g("gr","#3fa65a")}${g("bl","#2a73ac")}</defs><g class="ab-wave">${'<path/>'.repeat(m?22:34)}</g>`;
  if(m)o+=route("or",[.08,.8],[.2,.55],[.62,.62],6)+route("gr",[.3,.24],[.75,.08],[.9,.34],7)+node("or",.08,.8,8,0)+node("gr",.9,.34,8,1.2)+icon("tag","or",.8,.13,s,1)+icon("leg","or",.2,.9,s,3)+icon("leaf","gr",.14,.12,s,2)+icon("truck","bl",.84,.74,s,4)+ring("gr",.12,.52,5,2)+dot("or",.9,.56,4,.6,1)+dot("or",.45,.88,4,.6,4)+spark(.5,.1,9,"#f7b267",0)+spark(.72,.9,10,"#a9c8e4",1.5);
  else o+=route("or",[.067,.76],[.17,.5],[.36,.52],7)+route("or",[.4,.62],[.5,.4],[.62,.5],6)+route("gr",[.7,.32],[.86,.14],[.94,.45],7.5)+route("bl",[.24,.2],[.36,.06],[.52,.17],8)
  +node("or",.067,.76,10,0)+node("gr",.521,.6,7,1)+node("gr",.94,.45,10,1.7)+node("bl",.52,.17,7,.6)
  +icon("tag","or",.892,.2,s,1)+icon("leg","or",.106,.88,s,3)+icon("leaf","gr",.07,.2,s,2)+icon("bowl","or",.37,.4,s,4.4)+icon("truck","bl",.79,.8,s,.5)+icon("pin","gr",.63,.4,s,3.6)
  +ring("gr",.077,.62,7,2)+ring("or",.904,.57,5,4)+ring("bl",.3,.86,6,1)+dot("or",.11,.55,6,.55,1)+dot("or",.863,.66,6,.6,3)+dot("or",.512,.7,4,.6,5)+dot("gr",.2,.33,5,.5,2)+dot("bl",.7,.12,5,.45,4)
  +spark(.52,.44,10,"#f7a24f",0)+spark(.918,.83,22,"#cfe2f2",1.2)+spark(.17,.09,12,"#f7c58c",2.1)+spark(.42,.88,12,"#a9d6b4",.7)+spark(.76,.55,9,"#9cc0df",2.8);
  svg.innerHTML=o;lines=[...svg.querySelectorAll(".ab-wave path")]}
  // ribbon of thin lines that twists slowly: the lines cross where cos() passes zero
  function draw(t){const n=lines.length/2,step=Math.max(16,W/64),k=Math.PI*2/Math.max(W*.62,420);lines.forEach((p,j)=>{const b=j>=n,i=j%n,off=(i-(n-1)/2)*(H*.016);let d="";for(let x=-20;x<=W+step;x+=step){const u=x/W,base=b?H*(.3+.12*Math.sin(u*4+t*.22+2)):H*(.78-.36*u+.07*Math.sin(u*6+t*.3));const y=base+off*Math.cos(x*k+t*(b?-.26:.34)+(b?1.4:0))+Math.sin(x*k*1.7+t*.5+i*.05)*H*.018;d+=(d?"L":"M")+x.toFixed(1)+" "+y.toFixed(1)}p.setAttribute("d",d);p.style.opacity=(b?.2:.42)*(1-Math.abs(i-n/2)/n)})}
  // it runs only while the sign-in page is open; after signing in it is gone and uses nothing
  function frame(ms) { if (!shown()) { running = false; svg.replaceChildren(); return; } draw(ms / 1000); requestAnimationFrame(frame); }
  function start() {
    if (running || !shown()) { if (!shown() && !running) svg.replaceChildren(); return; }
    build(); draw(performance.now() / 1000);
    if (!still) { running = true; requestAnimationFrame(frame); }
  }
  new MutationObserver(start).observe(auth, { attributes: true, attributeFilter: ["class"] });
  let later;
  addEventListener("resize", () => { clearTimeout(later); later = setTimeout(() => { if (shown()) { build(); draw(performance.now() / 1000); } }, 120); });
  start();
})();
