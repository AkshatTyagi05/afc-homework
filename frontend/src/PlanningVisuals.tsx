import {useEffect,useState} from 'react';
import {errorText,request} from './api';

type BomNode={sku_code:string;name:string;item_type:string;uom:string;qty_per:number;children:BomNode[]};
type Material={sku_code:string;net_required?:number;gross_required?:number;available?:number;uom?:string};
type TreeState={loading:boolean;node?:BomNode;error?:string};
const show=(v:unknown)=>v===null||v===undefined?'Unavailable':String(v);
function Branch({node,materials,root=false}:{node:BomNode;materials:Map<string,Material>;root?:boolean}){
 const m=materials.get(node.sku_code),children=Array.isArray(node.children)?node.children:[];
 const line=<><strong>{node.name}</strong> <span className="tree-code">{node.sku_code} · {node.item_type}</span>{!root&&<span className="tree-values">Qty / parent: {show(node.qty_per)} {show(node.uom)}</span>}<span className="tree-values">Net required (project): {m?`${show(m.net_required)} ${show(m.uom)}`:'Unavailable'}</span></>;
 return children.length?<details className="bom-branch" open={root}><summary>{line}</summary><div className="bom-children">{children.map((c,i)=><Branch key={`${c.sku_code}-${i}`} node={c} materials={materials}/>)}</div></details>:<div className="bom-leaf">{line}</div>;
}
export function ProjectBom({skus,materials}:{skus:string[];materials:unknown}){
 const [trees,setTrees]=useState<Record<string,TreeState>>({});const skuKey=JSON.stringify([...new Set(skus.map(s=>s.trim()).filter(Boolean))].sort());
 useEffect(()=>{const codes=JSON.parse(skuKey) as string[];let active=true;setTrees(Object.fromEntries(codes.map(code=>[code,{loading:true}])));for(const code of codes){request<BomNode>(`/api/v1/catalog/skus/${encodeURIComponent(code)}/bom`).then(node=>{if(active)setTrees(current=>({...current,[code]:{loading:false,node}}))}).catch(e=>{if(active)setTrees(current=>({...current,[code]:{loading:false,error:errorText(e)}}))})}return()=>{active=false}},[skuKey]);
 const lookup=new Map<string,Material>();if(Array.isArray(materials))for(const m of materials){if(m&&typeof m==='object'&&typeof m.sku_code==='string')lookup.set(m.sku_code,m)}
 const codes=JSON.parse(skuKey) as string[];
 return <section className="panel"><div className="panel-heading"><h2>Project BOM trees</h2></div><p className="panel-subtitle">Live catalog structure per selected SKU. Net values are consolidated across the last simulated project, repeated where a component appears in multiple paths; unavailable before simulation or when not returned.</p>{!codes.length&&<p className="data-note">Enter a SKU to load its BOM.</p>}{codes.map(code=><div className="ent-group" key={code}>{!trees[code]||trees[code].loading?<p role="status">Loading {code} BOM…</p>:trees[code].error?<p role="alert" className="message error">{code}: {trees[code].error}</p>:trees[code].node?<Branch root node={trees[code].node!} materials={lookup}/>:<p>BOM unavailable for {code}.</p>}</div>)}</section>;
}
const day=86400000;
function asDay(v:unknown):number|null{if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(v))return null;const n=Date.parse(`${v}T00:00:00Z`);return Number.isFinite(n)&&new Date(n).toISOString().slice(0,10)===v?n:null}
type Operation={sku_code?:string;work_center?:string;start_date?:string;end_date?:string;late?:boolean};
export function Timeline({operations}:{operations:unknown}){
 if(!Array.isArray(operations))return <p className="data-note">Timeline unavailable: no operations returned.</p>;
 const valid=operations.map((op:Operation)=>({op,start:asDay(op.start_date),end:asDay(op.end_date)})).filter((x):x is {op:Operation;start:number;end:number}=>x.start!==null&&x.end!==null&&x.end>=x.start);
 if(!valid.length)return <p className="data-note">Timeline unavailable: no operations with valid start and end dates.</p>;
 const first=Math.min(...valid.map(x=>x.start)),last=Math.max(...valid.map(x=>x.end)),span=(last-first)/day+1;const missing=operations.length-valid.length;
 return <div className="timeline"><div className="timeline-axis"><span>{new Date(first).toISOString().slice(0,10)}</span><span>{new Date(last).toISOString().slice(0,10)}</span></div>{valid.map(({op,start,end},i)=><div className="timeline-row" key={i}><div className="timeline-label"><strong>{show(op.sku_code)}</strong><small>{show(op.work_center)} · {show(op.start_date)} → {show(op.end_date)}</small></div><div className="timeline-track" aria-label={`${show(op.sku_code)}, ${show(op.work_center)}, ${show(op.start_date)} to ${show(op.end_date)}`}><div className={`timeline-bar ${op.late?'late':''}`} style={{left:`${((start-first)/day/span)*100}%`,width:`${(((end-start)/day+1)/span)*100}%`}}/></div></div>)}<p className="data-note">Bars use calendar dates and include both start and end day. {missing>0?`${missing} operation(s) with missing or invalid dates are omitted from the bars; see the table below.`:''}</p></div>
}
