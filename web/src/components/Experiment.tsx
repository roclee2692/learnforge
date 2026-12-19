import {useState} from 'react'
import type {Lab} from '../data/lab'

export function Experiment({kind}:{kind:Lab}){
 const math=kind==='math',graph=kind==='graph'
 const [v,set]=useState(math?.7:graph?-4:2)
 const y=Number((math?v**3:graph?5+v:100/v**2).toPrecision(4))
 const label=math?'取样距离 h':graph?'边 B → A 的权重':'光源距离（米）'
 const result=math?`f(−h) = ${-y}　·　f(h) = ${y}`:graph?`直接走 2　·　绕行 ${y}　·　${y===2?'两路一样长':y<2?'绕行更短':'直接走更短'}`:`照度 ${y} lx　·　受光面积为原来的 ${Number((v*v).toFixed(2))} 倍`
 const xx=26+v*64
 return <div className="simulation">
 <b>改一个条件，观察变化</b>
 <svg role="img" aria-label={result} viewBox="0 0 320 135" fill="none" strokeWidth="2" stroke="currentColor">
 {math?<>
 <path d="M20 67H300M160 5V128" opacity=".28"/>
 <path d="M40 126 C120 8 200 126 280 8" strokeWidth="3"/>
 {[-1,1].map(d=><g key={d}><path d={`M${160+120*v*d} 67v${-59*d*y}`} strokeDasharray="3 3"/><circle cx={160+120*v*d} cy={67-59*d*y} r="5" fill="#ff8245"/></g>)}
 </>:graph?<><path d="M33 101L157 22L287 101" stroke={y<2?'#f98042':'currentColor'} strokeWidth={y<2?4:2}/><path d="M33 101H287" strokeWidth={y>2?4:2}/>
 {[[33,101,'S'],[157,22,'B'],[287,101,'A']].map(([x,z,t])=><g key={t}><circle cx={x} cy={z} r="16" fill="var(--paper)"/><text x={x} y={z} dy="5">{t}</text></g>)}
 <text x="83" y="49">5</text><text x="227" y="49">{v}</text><text x="160" y="122">2</text></>:<>
 <path d={`M26 67L${xx} ${67-v*14}v${28*v}Z`} fill="#ffb022" fillOpacity=".2" stroke="#f89a34"/>
 <circle cx="26" cy="67" r="7" fill="#ffb022" stroke="none"/>
 <path d={`M${xx} ${67-v*14}v${28*v}`} strokeWidth="5"/>
 <path d="M90 53v28" opacity=".5" strokeDasharray="3 3"/>
 </>}
 </svg>
 <label>{label}　<b>{v}</b><input type="range" min={math?.01:graph?-6:1} max={math?1:graph?2:4} step={math?.01:graph?1:.1} value={v} onChange={e=>set(+e.target.value)}/></label>
 <output>{result}</output>
 </div>
}
