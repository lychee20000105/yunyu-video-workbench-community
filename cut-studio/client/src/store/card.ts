import type {MotionWidget,WordToken} from '../types';
export function textCard(kind:MotionWidget['kind'],text:string,word:WordToken):MotionWidget {
  return {widget_id:crypto.randomUUID(),kind,primary_text:text,secondary_text:'',clip_id:null,clip_ids:[],
    source_id:word.source_id,start_word_id:word.word_id,animation:kind==='time_location_badge'?'type_pill':'slide_up',
    start_offset:0,duration:1.5,scale:.56,x_percent:50,y_percent:18,tilt_deg:0,sfx:'none'};
}

