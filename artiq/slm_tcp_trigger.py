from artiq.language.environment import (
    EnvExperiment,
    NumberValue,
    StringValue
)

from artiq.language.core import (
    kernel, rpc,
    delay, now_mu,
    at_mu, delay_mu
)

from artiq.language.units import (ms, us, ns)

import socket

class slm_trigger(EnvExperiment):

    def build(self):

        self.setattr_device("core")

        self.setattr_argument(
            "slots", 
            NumberValue(default=4, step=1, min=1, max=819, ndecimals=0),
            group='SLM settings')
        
        self.setattr_argument(
            "count", 
            NumberValue(default=10, step=1, min=1, ndecimals=0),
            group='SLM settings')
        
        self.setattr_argument(
            "interval",
            NumberValue(default=100*ms, unit="ms", min=0),
            group='SLM settings')

        self.setattr_argument(
            "slm_optime",
            NumberValue(default=21*ms, unit="ms", min=0),
            group='slm_settings')
        
        self.setattr_argument(
            "host",
            StringValue(default="10.128.11.40"),
            group='TCP settings')
        
        self.setattr_argument(
            "port",
            NumberValue(default=5555, step=1, min=1, max=65535, ndecimals=0),
            group='TCP settings')

    def prepare(self):

        self.sequence = [i % self.slots for i in range(self.count)]

    def run(self):

        print("Starting sequence:")
        print(self.sequence)

        with socket.create_connection((self.host, self.port), timeout=10) as conn:
            ## build TCP connection
            conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            self.conn = conn
            with conn.makefile('rb') as reader:
                self.reader = reader
                self.conn.sendall(b'PING\n')
                reply = self.reader.readline(1024)
                print('Host reply: ',reply)
                if reply != b'PONG\n':
                    raise RuntimeError('SLM connection failed')
                self.krun()

        print("Finished")

    @kernel
    def krun(self):

        self.core.reset()
        t_start_rtio = self.core.get_rtio_counter_mu()
        for idx in self.sequence:
            self.core.wait_until_mu(now_mu())
            self.select_slot(idx)
            self.core.break_realtime()
            delay(self.slm_optime)
            # other operations
            delay(self.interval)
        self.core.wait_until_mu(now_mu())
        t_finish_rtio = self.core.get_rtio_counter_mu()
        duration_total = self.core.mu_to_seconds(t_finish_rtio-t_start_rtio)
        print("Total duration", duration_total)
        print("Average communication time", (duration_total-self.count*(self.interval+self.slm_optime))/self.count)

    @rpc
    def select_slot(self, index):

        command = f'SELECT {index}\n'
        send = command.encode('ascii')
        self.conn.sendall(send)
        reply = self.reader.readline(1024)
        if not reply.endswith(b"\n"):
            raise RuntimeError('Incomplete response')
        response = reply.decode('ascii').strip()
        print(response)
        if not response.startswith("OK "):
            raise RuntimeError('Switch failed')
        

    def analyze(self):
        print(f'sequence length: {len(self.sequence)}')