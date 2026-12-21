// A review link may describe an initial monitor view. It cannot submit edits.
function initialView(){
  const args=new URLSearchParams(location.search);
  if(args.get("mode")!=="cut"||!args.has("desk"))return {};
  try{
    const value=JSON.parse(args.get("desk"));
    return value&&typeof value==="object"&&!Array.isArray(value)?value:{};
  }catch{return {};}
}
export const view=initialView();

export function choice(control,key){
  if([...control.options].some(option=>option.value===view[key]))control.value=view[key];
}

