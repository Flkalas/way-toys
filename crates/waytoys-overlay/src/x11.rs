use super::{Mode, Rect, paint_overlay, rectangle, report_selection};
use std::time::{Duration, Instant};
use waytoys_desktop::x11::{
    Display, Output, Result, Surface,
    x11rb::{connection::Connection, protocol::Event},
};

fn local(output: &Output, x: i16, y: i16) -> (f64, f64) {
    (
        f64::from(x) - f64::from(output.x),
        f64::from(y) - f64::from(output.y),
    )
}

fn start_at(outputs: &[Output], x: i16, y: i16) -> Option<(usize, (f64, f64))> {
    outputs.iter().enumerate().find_map(|(i, output)| {
        let (x, y) = local(output, x, y);
        (x >= 0. && y >= 0. && x < f64::from(output.width) && y < f64::from(output.height))
            .then_some((i, (x, y)))
    })
}

struct Layer {
    surface: Surface,
    selection: Option<Rect>,
    dirty: bool,
}

impl Layer {
    fn draw(&mut self, index: usize, pixels: &mut Vec<u8>) -> Result<()> {
        let output = &self.surface.output;
        let size = (u32::from(output.width), u32::from(output.height));
        pixels.resize(
            usize::from(output.width) * usize::from(output.height) * 4,
            0,
        );
        paint_overlay(pixels, size, 1, index, self.selection);
        self.surface.paint(pixels)?;
        self.dirty = false;
        Ok(())
    }
}

pub fn run(mode: Mode) -> Result<()> {
    let display = Display::open()?;
    let select = mode == Mode::Select;
    let mut pixels = Vec::new();
    // A single grab covers every monitor on the root. Always translate
    // motion and release relative to the monitor where the drag started.
    'outputs: loop {
        let outputs = display.outputs()?;
        let mut layers = Vec::new();
        for (index, output) in outputs.iter().enumerate() {
            let mut surface = Surface::new(
                display.clone(),
                output.clone(),
                "waytoys-overlay",
                select,
                true,
            )?;
            // The keyboard grab below already delivers Escape. Moving the
            // X input focus as well can race the WM on teardown.
            surface.show(false)?;
            println!(
                "output added id={index} name={:?} logical_size={}x{} scale=1",
                output.name, output.width, output.height
            );
            layers.push(Layer {
                surface,
                selection: None,
                dirty: true,
            });
        }
        if select {
            layers[0].surface.grab()?;
        }
        for (index, layer) in layers.iter_mut().enumerate() {
            layer.draw(index, &mut pixels)?;
            let (w, h) = (layer.surface.output.width, layer.surface.output.height);
            println!("surface configured output={index} logical={w}x{h} scale=1 buffer={w}x{h}");
        }
        let mut drag = None;
        let mut check = Instant::now();
        loop {
            while let Some(event) = display.conn.poll_for_event()? {
                match event {
                    Event::Expose(e) if e.count == 0 => {
                        if let Some(layer) =
                            layers.iter_mut().find(|l| l.surface.window == e.window)
                        {
                            layer.dirty = true;
                        }
                    }
                    Event::KeyPress(e) if select && display.keysym(e.detail)? == 0xff1b => {
                        println!("selection cancelled");
                        break 'outputs;
                    }
                    Event::ButtonPress(e) if select && e.detail == 1 => {
                        drag = start_at(&outputs, e.root_x, e.root_y);
                    }
                    Event::MotionNotify(e) => {
                        if let Some((i, start)) = drag {
                            let end = local(&outputs[i], e.root_x, e.root_y);
                            layers[i].selection = Some(rectangle(start, end));
                            layers[i].dirty = true;
                        }
                    }
                    Event::ButtonRelease(e) if e.detail == 1 => {
                        if let Some((i, start)) = drag {
                            if display.outputs()? == outputs {
                                let end = local(&outputs[i], e.root_x, e.root_y);
                                report_selection(i, rectangle(start, end));
                            } else {
                                println!("selection cancelled: outputs changed");
                            }
                            break 'outputs;
                        }
                    }
                    _ => {}
                }
            }
            // XRandR virtual monitor changes need not change root dimensions.
            if check.elapsed() >= Duration::from_millis(400) {
                if display.outputs()? != outputs {
                    if drag.is_some() {
                        println!("selection cancelled: outputs changed");
                        break 'outputs;
                    }
                    for index in 0..outputs.len() {
                        println!("output removed index={index}");
                    }
                    continue 'outputs;
                }
                display.check_compositor()?;
                check = Instant::now();
            }
            // Coalesce motion events before sending a full ARGB buffer.
            if layers.iter().any(|l| l.dirty) {
                for (index, layer) in layers.iter_mut().enumerate().filter(|(_, l)| l.dirty) {
                    layer.draw(index, &mut pixels)?;
                }
            } else {
                display.wait(Duration::from_millis(200))?;
            }
        }
    }
    println!("overlay closed");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_start_output_determines_local_coordinates() {
        let left = Output {
            name: "left".into(),
            x: -800,
            y: 50,
            width: 800,
            height: 600,
        };
        let right = Output {
            name: "right".into(),
            x: 0,
            y: 0,
            width: 900,
            height: 700,
        };
        let outputs = [left, right];
        assert_eq!(start_at(&outputs, -1, 49), None);
        assert_eq!(start_at(&outputs, -1, 50), Some((0, (799., 0.))));
        assert_eq!(start_at(&outputs, 0, 50), Some((1, (0., 50.))));
        assert_eq!(start_at(&outputs, 900, 20), None);
        assert_eq!(local(&outputs[1], -1, 60), (-1., 60.));
    }
}
