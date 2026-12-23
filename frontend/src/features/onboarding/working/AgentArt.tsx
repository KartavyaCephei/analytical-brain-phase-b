import "./analysis.css";
import { useId } from "react";
import type { Schemas } from "../../../api/client";
import { LockKeyhole, TriangleAlert } from "lucide-react";

type Job = Schemas["WorkingStep"];
const range = (n:number)=>Array.from({length:n},(_,i)=>i);
const move = (x:number,y:number)=>"translate("+String(x)+" "+String(y)+")";
const delay = (n:number)=>({animationDelay:String(-n)+"s"});

function Sheet({solid=false}:{solid?:boolean}) {
  return <>
    <path d="M-90 90H90V-90L98-82V98H-82Z" className="fill-border-strong stroke-muted" />
    <path d="M90 90 98 98" />
    <rect x="-90" y="-90" width="180" height="180" className={solid?"fill-brand-soft":"fill-surface"} />
    <path d="M-90-57H90M-40-90V90M26-90V90" className="stroke-border-strong" />
    {range(5).map(i=><g key={i} transform={move(0,-42+i*28)}>
      <path d="M-90 14H90" opacity=".23"/>
      <path d="M-78 0h24M-26 0H9M38 0h31" opacity=".48" strokeWidth="4" strokeDasharray={i%2?"11 4":"24 6"}/>
    </g>)}
    <path d="M-81-74h26M-26-74H8M38-74h33" strokeWidth="6"/>
  </>;
}

function Operation({job,demo}:{job:Job;demo:boolean}) {
  switch(job) {
    case "scan_tables": return <>{[0,1,2].map(i=><g key={i} transform={move(-i*35,-i*35)}>
      <g data-loop="" className="animate-[analysis-catalog_3.9s_ease-in-out_infinite]" style={delay((2-i)*1.3)}><Sheet solid={i===2}/></g>
    </g>)}</>;
    case "measure_tables": return <>
      <Sheet/>
      <g data-loop="" className="animate-[analysis-laser_3.2s_ease-in-out_infinite_alternate]">
        <rect x="-90" y="-18" width="180" height="36" className="fill-brand/20 stroke-none"/>
        <path d="M-98 0H98" strokeWidth="5" className="stroke-brand" />
        <path d="M-91 0-161-70H19L89 0Z" className="fill-brand/10 stroke-brand" />
        <rect x="-169" y="-75" width="198" height="10" rx="4" className="fill-brand" strokeWidth="2"/>
        {range(7).map(i=><path key={i} d="M0 0 70 70" transform={move(-156+i*28,-70)} className="stroke-brand" strokeDasharray="3 3"/>)}
      </g>
    </>;
    case "personal_data": return <>
      <Sheet/>
      <rect x="-38" y="-88" width="62" height="176" className="fill-brand-soft/65 stroke-none" />
      {range(5).map(i=><g key={i} transform={move(-34,i*28-51)}>
        <g data-loop="" className="animate-[analysis-redact_3.8s_ease-in-out_infinite]" style={delay(2-i*.3)}>
          <rect width="54" height="18" rx="5" className="fill-brand" />
          {[11,22,33,44].map(x=><circle key={x} cx={x} cy="9" r="2" className="fill-brand-soft stroke-none"/>)}
        </g>
      </g>)}
    </>;
    case "data_problems": return <>
      <Sheet/>
      {[-42,42].map((y,i)=><g key={y} transform={move(0,y)}>
        <rect x="-88" y="-11" width="176" height="22" className="fill-subtle" strokeDasharray="3 4"/>
        <g data-loop="" className="animate-[analysis-isolate-row_3.8s_ease-in-out_infinite]" style={delay(i*1.6)}>
          <rect x="-88" y="-11" width="176" height="22" className="fill-brand-soft" />
          <path d="M-76 0h38M-22 0h47M60-5l10 10M60 5l10-10" strokeWidth="4"/>
        </g>
      </g>)}
    </>;
    case "describe": return <>
      <Sheet/>
      {range(3).map(i=><g transform={move(-74,i*44-48)} key={i}>
        <g data-loop="" className="animate-[analysis-attach-tag_4s_ease-in-out_infinite]" style={delay(2.4-i*.6)}>
          <path d="M0 0H135L150 15 135 30H0Z" className={i===1?"fill-brand-soft":"fill-surface"}/>
          <circle cx="133" cy="15" r="4"/>
          <text x="9" y="20" className="fill-brand stroke-none font-mono text-sm">{demo?["Invoice no.","Invoice date","Retailer"][i]:["Field","Table","Label"][i]}</text>
        </g>
      </g>)}
    </>;
    case "joins": return <>
      {[-68,68].map(x=><g key={x} transform={move(x,0)+" scale(.48)"}><Sheet solid={x>0}/></g>)}
      <path data-loop="" d="M-52 10H52" className="animate-current stroke-brand" pathLength="100" strokeWidth="7" strokeDasharray="12 8"/>
    </>;
    case "levels": return <>{[0,1,2].map(i=><g key={i} transform={move(-i*44,-i*44)+" scale("+String(1-i*.24)+")"}>
      <g data-loop="" className="animate-[analysis-rank_3s_ease-in-out_infinite]" style={delay(i*.6)}><Sheet solid={i===2}/></g>
    </g>)}</>;
    case "rules": return <><Sheet/>{range(5).map(i=><g key={i} transform={move(44,i*28-42)}>
      <path data-loop="" d={i===2?"M0-6 12 6M0 6 12-6":"M0 0l5 6 12-14"} strokeWidth="5" pathLength="1" className="animate-[analysis-verify_3s_ease-in-out_infinite]" style={delay(2-i*.33)}/>
    </g>)}</>;
    case "metrics": return <>{[-1,1].map(i=><g key={i} transform={move(i*70,0)}>
      <rect data-loop="" x="-29" y="-29" width="58" height="58" className={i>0?"animate-[analysis-combine_3s_ease-in-out_infinite] fill-brand-soft":"animate-[analysis-combine_3s_ease-in-out_infinite] fill-page"} style={{animationDirection:i===1?"normal":"reverse"}}/>
    </g>)}<path d="M-15 0H15M0-15V15" strokeWidth="6"/></>;
    case "drivers": return <>{range(5).map(i=><g key={i} transform={move(-80,-70+i*35)}>
      <rect data-loop="" width={160-i*24} height="22" className={i?"animate-[analysis-weigh_3s_ease-in-out_infinite_alternate] fill-surface":"animate-[analysis-weigh_3s_ease-in-out_infinite_alternate] fill-brand-soft"} style={delay(i*.23)}/>
    </g>)}</>;
    case "check_numbers": return <>{[-1,1].map(i=><g key={i} transform={move(0,i*23)}>
      <rect data-loop="" x="-83" y="-12" width="166" height="24" className={i>0?"animate-[analysis-align-results_3s_ease-in-out_infinite] fill-brand-soft":"animate-[analysis-align-results_3s_ease-in-out_infinite] fill-surface"} style={delay(i>0?0:1.5)}/>
    </g>)}</>;
  }
}

export function AgentArt({job,share,demo}:{job:Job;share:number;demo:boolean}) {
  const shadow = useId();
  return <svg viewBox="0 0 640 364" className="h-full w-full overflow-visible" aria-hidden="true" fill="none" stroke="var(--color-text-2)" strokeWidth="1.1" strokeLinejoin="round" strokeLinecap="round">
    <defs><radialGradient id={shadow}><stop stopColor="var(--color-ink)" stopOpacity=".24"/><stop offset="1" stopColor="var(--color-ink)" stopOpacity="0"/></radialGradient></defs>
    <ellipse cx="320" cy="256" rx="250" ry="104" fill={"url(#"+shadow+")"} stroke="none"/>
    <path d="M48 230 320 101 592 230 320 359Z" strokeDasharray="3 6" opacity=".3"/>
    <path d="M98 228V242L320 347 542 242V228" className="fill-border stroke-border-strong"/>
    <path d="M98 228 320 124 542 228 320 333Z" className="fill-page stroke-border-strong"/>
    <path d="M320 333v14M98 228V120M542 228V120M320 124V32" strokeDasharray="3 5" opacity=".5"/>
    <path d="M320 137 515 228 320 319 125 228Z" strokeDasharray="2 6" opacity=".55"/>
    {[0,1,2].map(i=><circle key={i} cx={345+i*9} cy={328-i*4.3} r="2.3" className="fill-brand stroke-none"/>)}
    <g transform={"matrix(1 .47 -1 .47 320 "+String(job==="scan_tables"?212:job==="levels"?207:178)+")"}>
      <Operation job={job} demo={demo}/>
    </g>
    {job==="personal_data"&&<g data-loop="" className="animate-[analysis-seal_3.8s_ease-in-out_infinite]">
      <rect x="279" y="35" width="82" height="82" rx="23" className="fill-brand-soft"/>
      <LockKeyhole x="298" y="53" width="44" height="44" strokeWidth="1.6"/>
    </g>}
    {job==="describe"&&<g data-loop="" className="animate-[analysis-caption_4s_ease-in-out_infinite]">
      <rect x="215" y="40" width="210" height="48" rx="10" className="fill-brand"/>
      <text x="320" y="70" textAnchor="middle" className="fill-white stroke-none text-base font-medium">{demo?["Invoice Number","Invoice Date","Retailer Code"][Math.min(2,Math.floor(share*3))]:"Business terms"}</text>
      <path d="M320 88V126" strokeDasharray="3 4"/>
    </g>}
    {job==="data_problems"&&<g data-loop="" className="animate-pulse"><TriangleAlert x="294" y="13" width="52" height="52" strokeWidth="1.25" className="fill-brand-soft"/></g>}
  </svg>;
}
