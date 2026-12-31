use chibi_tts::model::{Model,Options};
use zh_frontend::ZhFrontend;
use std::{env,fs,io::{self,BufRead,Cursor,Write},time::Instant};

// 常开着念的时候用固定的放大倍数，整句响度跟线上的日语一样（中位 -14 LUFS，用 重做/loud.py 量）。
const GAIN:f32=1.29;

fn main() -> Result<(),Box<dyn std::error::Error>> {
    let args:Vec<_>=env::args().collect();
    let serving=args.len()==2 && args[1]=="--serve";
    if args.len()!=3 && !serving {return Err("用法：fuyuka 中文句子 输出.wav，或 fuyuka --serve".into());}
    let model_path=env::current_exe()?.with_file_name("fuyuka-q8.gguf");
    let bytes=fs::read(model_path)?;
    let gguf=chibi_core::gguf::read(&bytes)?;
    let m=Model::new(&gguf)?;
    assert_eq!(m.config.voices, ["fuyuka"]);
    let front=ZhFrontend::new();
    if serving {
        // 一行一句进来；出去先是一行“ok 字节数”再跟那么多字节的 WAV，念不成是一行“no 原因”。
        let mut out=io::stdout().lock();
        writeln!(out,"ready")?;
        out.flush()?;
        for line in io::stdin().lock().lines() {
            match speak(&m,&front,&line?).and_then(|(audio,..)|wav(&m,&audio,GAIN)) {
                Ok(bytes)=>{writeln!(out,"ok {}",bytes.len())?; out.write_all(&bytes)?;}
                Err(e)=>writeln!(out,"no {}",e.to_string().replace('\n'," "))?,
            }
            out.flush()?;
        }
        return Ok(());
    }
    if args[1]=="--stdin" {
        println!("ready");
        io::stdout().flush()?;
        for line in io::stdin().lock().lines() {
            render(&m,&front,&line?,&args[2])?;
            io::stdout().flush()?;
        }
        return Ok(());
    }
    render(&m,&front,&args[1],&args[2])
}

#[cfg(feature="dialogue")]
fn spoken(text:&str, mut x:zh_frontend::FrontendOutput)->zh_frontend::FrontendOutput {
    // 按原文位置改读音，保留音素数量与标点边界。
    let chars:Vec<char>=text.chars().collect();
    let mut syllable=0;
    for n in 0..x.tones.len() {
        if x.tones[n]==0 {continue;}
        let py=&mut x.pinyin[syllable];
        syllable+=1;
        let Some(span)=x.symbol_spans[n] else {continue};
        let i=span.char_start;
        match &chars[i..] {
            ['种','着',..] if py=="zhong3" => {*py="zhong4".into(); x.tones[n]=4;}
            ['一','排',..] if py=="yi1" && (i==0 || chars[i-1]!='第') => {*py="yi4".into(); x.tones[n]=4;}
            ['扎',..] if py=="zha1" && (chars[..i].ends_with(&['头','发']) || chars[i..].starts_with(&['扎','辫'])) => {
                *py="za1".into(); x.symbols[n-1]="z".into();
            }
            _=>{}
        }
    }
    x
}

type Spoken=(Vec<f32>,Vec<usize>,zh_frontend::FrontendOutput);

fn speak(m:&Model,front:&ZhFrontend,text:&str)->Result<Spoken,Box<dyn std::error::Error>> {
    let x=front.frontend(text);
    #[cfg(feature="dialogue")]
    let x=spoken(text,x);
    let ids=x.symbols.iter().map(|t|m.config.symbols.iter().position(|s|s==t).ok_or_else(||format!("模型不认得音 {t}"))).collect::<Result<Vec<_>,_>>()?;
    if !ids.iter().any(|&n|m.config.phones[n]) {return Err("没有可读的文字".into());}
    let stress=x.tones.iter().map(|&v|v as usize).collect::<Vec<_>>();
    let opts=Options{voice:0,speed:0.97,pitch_range:1.08,pitch_shift:0.,seed:1};
    // 在帧扩展前保留句间停顿，末尾沿用模型自己的收声。
    let out=m.synthesize::<String>(&ids,&stress,&opts,None,None,|mut lengths|{
        let end=ids.iter().rposition(|&id|m.config.phones[id]).unwrap();
        for (n,t) in x.symbols[..end].iter().enumerate(){
            let seconds=match t.as_str(){
                ","=>0.23, "?"|"!"|"."=>0.40, "…"=>0.52, _=>continue
            };
            lengths[n]=lengths[n].max((seconds*m.config.sample_rate/m.config.hop as f32).round() as usize);
        }
        Ok(lengths)
    })?;
    Ok((out.audio,out.durations,x))
}

fn wav(m:&Model,audio:&[f32],gain:f32)->Result<Vec<u8>,Box<dyn std::error::Error>> {
    let gain=gain.min(0.98/audio.iter().map(|x|x.abs()).fold(1e-6_f32,f32::max));
    let mut bytes=Cursor::new(Vec::new());
    let mut out=hound::WavWriter::new(&mut bytes,hound::WavSpec{channels:1,sample_rate:m.config.sample_rate as u32,bits_per_sample:16,sample_format:hound::SampleFormat::Int})?;
    for x in audio {out.write_sample((x*gain*32767.).round() as i16)?;}
    out.finalize()?;
    Ok(bytes.into_inner())
}

fn render(m:&Model,front:&ZhFrontend,text:&str,path:&str)->Result<(),Box<dyn std::error::Error>> {
    let start=Instant::now();
    let (audio,durations,x)=speak(m,front,text)?;
    if env::var_os("FUKA_TIMING").is_some(){
        let mut start=0;
        for (symbol,&frames) in x.symbols.iter().zip(&durations){
            let end=start+frames*m.config.hop;
            if frames>0 {
                let rms=(audio[start..end].iter().map(|s|s*s).sum::<f32>()/(end-start) as f32).sqrt();
                println!("{} {} {:.1}",symbol,frames,20.*rms.log10());
            }
            start=end;
        }
    }
    // 试听用的，每句都放到一样的峰值
    let peak=audio.iter().map(|x|x.abs()).fold(0_f32,f32::max);
    fs::write(path,wav(m,&audio,0.94/peak.max(0.05))?)?;
    println!("{:.1} ms / {:.2} s  {:?}",start.elapsed().as_secs_f64()*1000.,audio.len() as f32/m.config.sample_rate as f32,x.pinyin);
    Ok(())
}
