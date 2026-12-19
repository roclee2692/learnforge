import {useEffect,useRef,useState} from 'react'

export function Terrain(){
 const ref=useRef<HTMLCanvasElement>(null)
 const [turn,rotate]=useState(0)
 const drag=useRef<number|null>(null)
 useEffect(()=>{
  const el=ref.current!
  function paint(){
   const r=el.getBoundingClientRect(),d=Math.min(2.5,devicePixelRatio||1)
   if(!r.width)return
   el.width=r.width*d;el.height=r.height*d
   const c=el.getContext('2d')!
   c.scale(el.width/840,el.height/500)
   const dark=getComputedStyle(el).getPropertyValue('--night').trim()==='1'
   const pt=(x:number,z:number)=>{
    const peak=(a:number,b:number,w:number,h:number)=>Math.exp(-(((x-a)/w)**2+((z-b)/h)**2))
    const v=peak(.595,.45,.148,.22)*209+peak(.79,.59,.182,.26)*88+peak(.316,.36,.14,.17)*79+peak(.28,.73,.22,.21)*53+peak(.91,.28,.13,.17)*76
    const wave=(Math.sin(x*16+z*8+turn*2)*11+Math.sin(z*14-10*x+turn)*7+Math.cos(x*27-5*z)*3)
    return [x*826+(z-.45)*132+Math.sin(z*5+turn)*20,160+z*291-v*(1+.07*Math.sin(turn+x*6))+wave*(1+v/210)]
   }
   const dot=(x:number,y:number,r:number,col:string)=>{c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.fillStyle=col;c.fill()}
   for(let i=0;i<840;i+=22)for(let j=18;j<490;j+=22)dot(i,j,.95,dark?'#dbe6ff38':'#354eb12a')
   for(let i=0;i<112;i++){
    const z=i/111, row=Array.from({length:161},(_,j)=>pt((j-12)/132,z))
    const path=new Path2D();row.forEach(([x,y],j)=>j?path.lineTo(x,y):path.moveTo(x,y))
    const fill=new Path2D(path);fill.lineTo(990,600);fill.lineTo(-200,600);fill.closePath()
    const hue=231+z*15
    c.fillStyle=dark?'#181d39':'#eff2ff';c.fill(fill)
    const g=c.createLinearGradient(0,58,0,456)
    g.addColorStop(0,dark?'#91bfff':'#5364ff');g.addColorStop(.42,dark?'#626fff':'#4156ea');g.addColorStop(.92,dark?'#303b85':'#a8b8f8')
    c.strokeStyle=g;c.lineWidth=.86+z*.19;c.stroke(path)
    for(let j=0;j<row.length;j++){
     const [x,y]=row[j], [xx,yy]=pt((j-12)/132,z+.01)
     c.strokeStyle='hsla('+hue+',88%,'+(dark?79:49)+'%,'+(j%3===0?.36:.16)+')'
     c.beginPath();c.moveTo(x,y);c.lineTo(xx,yy);c.stroke()
     if(i%8===0&&j%6===0)dot(x,y,1.2,dark?'#879afa':'#5069f0')
    }
   }
   const mark=(x:number,z:number,large=false)=>{
    const [a,b]=pt(x,z)
    dot(a,b,large?17:10,'#ff744332');dot(a,b,large?9:6,'#fff');dot(a,b,large?6:4,'#ff6239')
    if(large){
     c.strokeStyle='#ff693e';c.lineWidth=1.8;c.beginPath();c.moveTo(a,b);c.lineTo(a,b-48);c.stroke()
     c.fillStyle='#ff6031';c.beginPath();c.moveTo(a,b-48);c.lineTo(a+32,b-39);c.lineTo(a,b-29);c.fill()
    }
   }
   const route=[[.096,.82],[.24,.77],[.34,.64],[.45,.68],[.51,.58],[.595,.43]]
   c.setLineDash([4,5]);c.strokeStyle='#fa713a';c.lineWidth=2.1;c.beginPath()
   for(let k=0;k<route.length-1;k++){
    const [a,b]=route[k],[e,f]=route[k+1]
    for(let i=0;i<=30;i++){const t=i/30;const [u,v]=pt(a+(e-a)*t,b+(f-b)*(1-Math.cos(t*Math.PI))/2);c.lineTo(u,v)}
   }c.stroke();c.setLineDash([]);mark(.24,.77);mark(.45,.68);mark(.595,.43,true)
  }
  const ro=new ResizeObserver(paint);ro.observe(el)
  const mo=new MutationObserver(paint);mo.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']})
  const mq=matchMedia('(prefers-color-scheme: dark)');mq.addEventListener('change',paint);paint()
  return()=>{ro.disconnect();mo.disconnect();mq.removeEventListener('change',paint)}
 },[turn])
 return <canvas ref={ref} className="terrain" aria-label="地形插画，可拖动改变曲面" onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);drag.current=e.clientX}} onPointerMove={e=>{if(drag.current!==null){rotate(turn+(e.clientX-drag.current)*.015);drag.current=e.clientX}}} onLostPointerCapture={()=>drag.current=null}/>
}

export function Sketch({kind}:{kind:string}){
 return <svg viewBox="0 0 180 122" aria-hidden="true" className={'sketch '+kind} fill="none" stroke="currentColor" strokeWidth="1.3">
 {kind==='math'?<>
  {Array.from({length:21},(_,i)=><path key={i} d={`M6 ${112-i*2.5}Q85 ${125-i*2} 155 ${8+i*3}`} opacity={.13+i*.03}/>)}
  <path d="M14 68H167M82 8V115" strokeDasharray="2 4" opacity=".48"/><path d="M9 112C87 3 97 136 163 10" strokeWidth="2.4"/>
  <path d="M34 51L132 92" /><circle cx="82" cy="71" r="4" fill="currentColor"/>
 </>:kind==='graph'?<>
 {[[0,1],[1,2],[0,3],[1,3],[3,4],[4,5],[2,5],[1,4],[2,4],[3,6],[6,5]].map(([i,j])=>{
 const nodes=[[20,63],[66,20],[129,27],[70,71],[115,60],[159,74],[100,106]]
 return <path key={i+':'+j} d={'M'+nodes[i]+'L'+nodes[j]} opacity=".57"/>})}
 <path d="M20 63L66 20L115 60L159 74" strokeWidth="3"/>
 {[[20,63],[66,20],[129,27],[70,71],[115,60],[159,74],[100,106]].map(([x,y],i)=><g key={i}><circle cx={x} cy={y} r="7" fill="var(--paper)"/><circle cx={x} cy={y} r="3" fill="currentColor"/></g>)}
 </>:<>
 {Array.from({length:17},(_,i)=><path key={i} d={`M16 34 L156 ${10+i*6.5}`} opacity=".42"/>)}
 <path d="M65 19L85 25V81L65 70ZM124 12L155 21V110L124 90Z" fill="currentColor" fillOpacity=".15"/><circle cx="16" cy="34" r="5" fill="currentColor"/>
 <path d="M19 92H83M90 99H153" strokeDasharray="3 4"/>
 </>}
 </svg>
}
