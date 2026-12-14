"""Deterministic stereo score and Foley building blocks. All times are in seconds."""
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfilt, fftconvolve


class Score:
    def __init__(self, duration, seed=0, rate=48000):
        self.rate = rate
        self.rng = np.random.default_rng(seed)
        self.audio = np.zeros((round(duration*rate), 2), 'f4')

    def time(self, seconds):
        return np.arange(round(seconds*self.rate))/self.rate

    def put(self, at, mono, gain=1., pan=0.):
        start = round(at*self.rate)
        n = min(len(mono), len(self.audio)-start)
        skip = max(-start, 0)
        if n <= skip:
            return
        a = np.broadcast_to(pan, (len(mono),))[skip:n]
        x = np.asarray(mono[skip:n])*gain
        theta = (np.clip(a, -1, 1)+1.)*(np.pi/4)
        out = self.audio[start+skip:start+n]
        out[:, 0] += x*np.cos(theta)
        out[:, 1] += x*np.sin(theta)

    def noise(self, t, low, high):
        filt = butter(3, [low, high], 'bandpass', fs=self.rate, output='sos')
        x = sosfilt(filt, self.rng.normal(size=len(t)))
        return x/max(1e-8, np.std(x))

    def note(self, at, key, length, level, voice='harp', pan=0.):
        """Harmonic voices with independent attack, drift, inharmonicity and release."""
        hz = 440*2**((key-69)/12)
        t = self.time(length)
        w = 2*np.pi*hz*t
        x = np.zeros_like(t)
        if voice == 'bow':
            for d in (-.003, 0., .0023):
                phase = self.rng.uniform(0, 6.28)
                vib = .00028*hz*np.sin(2*np.pi*self.rng.uniform(4., 5.6)*t+phase)
                for h in range(1, 10):
                    x += np.sin((w*(1+d)+vib+phase)*h+.11*h*h)*(.45/h**1.32)
            env = np.sin(np.pi*t/length)**.84
        elif voice == 'air':
            ph = w+.23*np.sin(29*t)*np.minimum(t*3, 1)+1.1*np.exp(-t*18)
            x = np.sin(ph)+.19*np.sin(2*ph)+.048*np.sin(3*ph)+.04*self.noise(t, hz, hz*2.5)
            env = np.sin(np.pi*t/length)**.59
        else:
            ratios = {'harp': [1, 2.001, 3.003, 4.01, 5.014, 6.035],
                      'glass': [1, 2.003, 2.76, 4.13, 5.43], 'bass': [1, 2, 3]}[voice]
            for i, r in enumerate(ratios):
                if hz*r < self.rate*.47:
                    x += np.sin(w*r+.16*i)*np.exp(-(3.+i*2.25)*t/length)/(i+1)**1.64
            env = 1.-np.exp(-t*(450 if voice != 'bass' else 45))
        self.put(at, x*env*np.minimum(1., (length-t)/.09), level, pan)

    def swell(self, at, length, level, low=70, high=1400, pan=.6):
        t = self.time(length)
        env = np.sin(np.pi*t/length)**3
        x = self.noise(t, low, high)+env**4*self.noise(t, high, min(.46*self.rate, high*3))*.28
        self.put(at, x*env, level, pan*(2*t/length-1))

    def impact(self, at, level=1., hz=44.):
        t = self.time(2.8)
        x = np.sin(2*np.pi*(hz*t+1.6*(1.-np.exp(-45*t))))
        x += .35*self.noise(t, 45, 190)*np.exp(-5*t)
        self.put(at, x*(1-np.exp(-290*t))*np.exp(-2.35*t), level)

    def room(self, seconds=3.8, wet=.32):
        """Stereo decorrelated convolution tails and early reflections."""
        t = self.time(seconds)
        for i in range(2):
            ir = self.noise(t, 140, 5800)*np.exp(-7*t/seconds)
            ir[t < .028] = 0
            ir /= np.linalg.norm(ir)+1e-9
            for delay, level in ((.053, .43), (.101, .33), (.163, .19)):
                if delay+.01 < seconds:
                    ir[int((delay+.009*i)*self.rate)] += level
            self.audio[:, i] += wet*fftconvolve(self.audio[:, i], ir.astype('f4'))[:len(self.audio)]

    def write(self, path: Path, peak=.7, fade=.6):
        n = min(round(self.rate*fade), len(self.audio))
        y = self.audio.copy()
        if n:
            y[-n:] *= np.linspace(1., 0., n)[:, None]
        y *= peak/max(1.e-8, np.abs(y).max())
        sf.write(str(path), y, self.rate, subtype='PCM_24')
