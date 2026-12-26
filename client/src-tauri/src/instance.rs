use std::io::{self, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::Duration;

const HELLO: &[u8] = b"psluyong-lite/1";
const SHOW: &[u8] = b"show";
const ACK: &[u8] = b"ok";
const TIMEOUT: Duration = Duration::from_secs(2);

fn configure(stream: &TcpStream) -> io::Result<()> {
    stream.set_read_timeout(Some(TIMEOUT))?;
    stream.set_write_timeout(Some(TIMEOUT))
}

pub fn accept_show(stream: &mut TcpStream) -> io::Result<bool> {
    configure(stream)?;
    stream.write_all(HELLO)?;
    let mut command = [0; SHOW.len()];
    stream.read_exact(&mut command)?;
    if command != SHOW {
        return Ok(false);
    }
    stream.write_all(ACK)?;
    Ok(true)
}

pub fn notify(address: &str) -> io::Result<bool> {
    let Some(address) = address.to_socket_addrs()?.next() else {
        return Ok(false);
    };
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(300))?;
    configure(&stream)?;
    let mut greeting = [0; HELLO.len()];
    stream.read_exact(&mut greeting)?;
    if greeting != HELLO {
        return Ok(false);
    }
    stream.write_all(SHOW)?;
    let mut reply = [0; ACK.len()];
    stream.read_exact(&mut reply)?;
    Ok(reply == ACK)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    #[test]
    fn only_confirmed_instance_receives_show() {
        for existing in [true, false] {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            let address = listener.local_addr().unwrap();
            let server = thread::spawn(move || {
                let (mut stream, _) = listener.accept().unwrap();
                if existing {
                    assert!(accept_show(&mut stream).unwrap());
                } else {
                    stream.write_all(&[0; HELLO.len()]).unwrap();
                    assert_eq!(stream.read(&mut [0; 4]).unwrap(), 0);
                }
            });
            assert_eq!(notify(&address.to_string()).unwrap(), existing);
            server.join().unwrap();
        }
    }
}
