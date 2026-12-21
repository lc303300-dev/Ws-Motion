// Executed in an isolated AfterFX -m process with generated fixtures only.
(function(){
  var f = new File(PROBE + "/measure.json");
  f.encoding = "UTF-8";
  var rows = [];
  try {
    for (var n=0;n<CASES.length;n++) {
      var out = PROBE + "/" + CASES[n] + "/ae";
      $.global.MOTIONFORGE = {out:out,aep:out+"/test.aep",srgb:true,headless:true,
        frames:out+"/"+RUN,verificationAep:out+"/"+RUN+"/queue.aep",indices:[3,4,5,6,7,8,9,10,11,12,13,14]};
      if (DIRECT) {
        app.beginSuppressDialogs();
        app.open(new File(PROBE+"/"+CASES[n]+"/04-deliver/after-effects/direct/project.aep"));
        app.endSuppressDialogs(false);
      } else $.evalFile(new File(BUILDER));
      var shot=null, fps=CASES[n]==="double-fps"?24:12;
      for(var j=1;j<=app.project.numItems;j++) {
        var c=app.project.item(j);
        if (!(c instanceof CompItem)) continue;
        if (DIRECT && c.name==="Projection") {
          for (var t=fps/4;t<fps*1.25;t++) {
            var item=app.project.renderQueue.items.add(c), om=item.outputModule(1), names=om.templates;
            var template=null;
            for(var a=0;a<names.length;a++) if (/^[^_]*TIFF/i.test(names[a])) {template=names[a];break;}
            if(!template) throw Error("Missing TIFF template");
            om.applyTemplate(template);
            om.file=new File(out+"/"+RUN+"/sample-"+t+"-[#####].tif");
            item.timeSpanStart=t/fps;
            item.timeSpanDuration=1/fps;
          }
        }
        if (c.name.indexOf("3D - ")===0) shot=c;
      }
      if (!shot) throw Error("No shot "+out);
      for(var i=1;i<=shot.numLayers;i++){
        var node=shot.layer(i);
        if(node.name.indexOf("Anchor - ")!==0) continue;
        var prop=node.property("ADBE Effect Parade").addProperty("ADBE Point Control").property(1);
        prop.expression="var p=thisLayer.toComp(anchorPoint); [p[0],p[1]]";
        for(var k=0;k<12;k++){
          var xy=prop.valueAtTime(k/12,false);
          if(prop.expressionError) throw Error(prop.expressionError);
          rows.push('["'+CASES[n]+'","'+node.name.substr(9)+'",'+k+','+xy[0]+','+xy[1]+']');
        }
      }
      if (app.project.renderQueue.numItems!==fps) throw Error("Incomplete render queue");
      app.project.renderQueue.render();
      app.project.close(CloseOptions.DO_NOT_SAVE_CHANGES);
      if(n+1<CASES.length) app.newProject();
    }
    f.open("w"); f.write("["+rows.join(",\n")+"]"); f.close();
  } catch(e) {f.open("w"); f.write(e.toString()+" line "+e.line); f.close();}
})();
