import numpy as np
import tkinter as tk
from tkinter import ttk, filedialog
import wave
import pygame
import os
import json
from dataclasses import dataclass
from pathlib import Path

# sound_presets.json lives in the repo root, regardless of the cwd.
PRESETS_PATH = Path(__file__).resolve().parent.parent / 'sound_presets.json'

@dataclass
class PhaseParams:
    frequency: float
    amplitude: float
    harmonic_freq: float
    harmonic_amp: float
    duration: float

class SoundGeneratorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Advanced Sound Generator")
        pygame.mixer.init()
        
        # Load presets from JSON file
        self.presets = self.load_presets()
        
        # Create main frame
        self.main_frame = ttk.Frame(root, padding="10")
        self.main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Initialize parameters for each phase
        self.phases = {
            'attack': {
                'frequency': tk.DoubleVar(value=1200),
                'amplitude': tk.DoubleVar(value=0.9),
                'harmonic_freq': tk.DoubleVar(value=2400),
                'harmonic_amp': tk.DoubleVar(value=0.3),
                'duration': tk.DoubleVar(value=0.005)
            },
            'sustain': {
                'frequency': tk.DoubleVar(value=800),
                'amplitude': tk.DoubleVar(value=0.75),
                'harmonic_freq': tk.DoubleVar(value=1600),
                'harmonic_amp': tk.DoubleVar(value=0.2),
                'duration': tk.DoubleVar(value=0.02)
            },
            'decay': {
                'frequency': tk.DoubleVar(value=600),
                'amplitude': tk.DoubleVar(value=0.5),
                'harmonic_freq': tk.DoubleVar(value=1200),
                'harmonic_amp': tk.DoubleVar(value=0.1),
                'duration': tk.DoubleVar(value=0.03)
            }
        }
        
        # Add global effects
        self.effects = {
            'reverb_amount': tk.DoubleVar(value=0.0),
            'reverb_decay': tk.DoubleVar(value=0.1)
        }
        
        # Create preset selector
        self.create_preset_selector()
        
        # Create UI sections
        self.create_phase_controls()
        self.create_effect_controls()
        self.create_playback_controls()

    def load_presets(self):
        try:
            with open(PRESETS_PATH, 'r') as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            print("Warning: Could not load presets file")
            return {}

    def create_preset_selector(self):
        preset_frame = ttk.LabelFrame(self.main_frame, text="Presets", padding="5")
        preset_frame.grid(row=0, column=0, columnspan=4, sticky=(tk.W, tk.E), pady=5)
        
        # Create and populate the combobox
        self.preset_var = tk.StringVar()
        self.preset_combobox = ttk.Combobox(
            preset_frame, 
            textvariable=self.preset_var,
            values=['Custom'] + list(self.presets.keys()),
            state='readonly'
        )
        self.preset_combobox.set('Custom')
        self.preset_combobox.grid(row=0, column=0, sticky=(tk.W, tk.E), padx=5)
        self.preset_combobox.bind('<<ComboboxSelected>>', self.apply_preset)

    def apply_preset(self, event=None):
        selected_preset = self.preset_var.get()
        if selected_preset == 'Custom':
            return
            
        preset_data = self.presets.get(selected_preset)
        if not preset_data:
            return
            
        # Update all phases based on the preset
        for phase in ['attack', 'sustain', 'decay']:
            phase_data = preset_data[phase]
            
            # Set frequency
            self.phases[phase]['frequency'].set(phase_data['frequency'])
            
            # Set amplitude
            self.phases[phase]['amplitude'].set(phase_data['amplitude'])
            
            # Set harmonic parameters
            self.phases[phase]['harmonic_freq'].set(phase_data['harmonic_freq'])
            self.phases[phase]['harmonic_amp'].set(phase_data['harmonic_amp'])
            
            # Set duration
            self.phases[phase]['duration'].set(phase_data['duration'])
        
        # Update effects
        self.effects['reverb_amount'].set(preset_data['effects']['reverb_amount'])
        self.effects['reverb_decay'].set(preset_data['effects']['reverb_decay'])

    def create_phase_controls(self):
        phases = ['attack', 'sustain', 'decay']
        for i, phase in enumerate(phases):
            frame = ttk.LabelFrame(self.main_frame, text=f"{phase.title()} Phase", padding="5")
            frame.grid(row=i+1, column=0, columnspan=4, sticky=(tk.W, tk.E), pady=5)  # Updated row position
            
            # Create controls for each parameter in the phase
            self.create_slider(f'Frequency (Hz)', f'{phase}_frequency', 
                             200, 2000, frame, 0, self.phases[phase]['frequency'])
            self.create_slider(f'Amplitude', f'{phase}_amplitude',
                             0.0, 1.0, frame, 1, self.phases[phase]['amplitude'])
            self.create_slider(f'Harmonic Freq (Hz)', f'{phase}_harmonic_freq',
                             400, 4000, frame, 2, self.phases[phase]['harmonic_freq'])
            self.create_slider(f'Harmonic Amp', f'{phase}_harmonic_amp',
                             0.0, 1.0, frame, 3, self.phases[phase]['harmonic_amp'])
            self.create_slider(f'Duration (s)', f'{phase}_duration',
                             0.001, 0.2, frame, 4, self.phases[phase]['duration'])

    def create_effect_controls(self):
        effects_frame = ttk.LabelFrame(self.main_frame, text="Effects", padding="5")
        effects_frame.grid(row=4, column=0, columnspan=4, sticky=(tk.W, tk.E), pady=5)
        
        self.create_slider('Reverb Amount', 'reverb_amount',
                         0.0, 1.0, effects_frame, 0, self.effects['reverb_amount'])
        self.create_slider('Reverb Decay (s)', 'reverb_decay',
                         0.1, 2.0, effects_frame, 1, self.effects['reverb_decay'])

    def create_slider(self, label, param_name, min_val, max_val, parent_frame, row, variable):
        ttk.Label(parent_frame, text=label).grid(row=row, column=0, sticky=tk.W)
        slider = ttk.Scale(parent_frame, from_=min_val, to=max_val,
                         variable=variable, orient=tk.HORIZONTAL)
        slider.grid(row=row, column=1, columnspan=2, sticky=(tk.W, tk.E), padx=5)
        value_label = ttk.Label(parent_frame, textvariable=variable)
        value_label.grid(row=row, column=3, sticky=tk.E)

    def generate_phase_sound(self, phase_params: PhaseParams, sample_rate: int):
        num_samples = int(phase_params.duration * sample_rate)
        t = np.linspace(0, phase_params.duration, num_samples, False)
        
        # Generate base frequency
        base_sound = np.sin(2 * np.pi * phase_params.frequency * t)
        
        # Add harmonics
        if phase_params.harmonic_amp > 0:
            harmonic = np.sin(2 * np.pi * phase_params.harmonic_freq * t)
            sound = (base_sound * (1 - phase_params.harmonic_amp) + 
                    harmonic * phase_params.harmonic_amp)
        else:
            sound = base_sound
            
        return sound * phase_params.amplitude

    def generate_sound(self):
        sample_rate = 44100
        
        # Generate sound for each phase
        attack_params = PhaseParams(
            frequency=self.phases['attack']['frequency'].get(),
            amplitude=self.phases['attack']['amplitude'].get(),
            harmonic_freq=self.phases['attack']['harmonic_freq'].get(),
            harmonic_amp=self.phases['attack']['harmonic_amp'].get(),
            duration=self.phases['attack']['duration'].get()
        )
        sustain_params = PhaseParams(
            frequency=self.phases['sustain']['frequency'].get(),
            amplitude=self.phases['sustain']['amplitude'].get(),
            harmonic_freq=self.phases['sustain']['harmonic_freq'].get(),
            harmonic_amp=self.phases['sustain']['harmonic_amp'].get(),
            duration=self.phases['sustain']['duration'].get()
        )
        decay_params = PhaseParams(
            frequency=self.phases['decay']['frequency'].get(),
            amplitude=self.phases['decay']['amplitude'].get(),
            harmonic_freq=self.phases['decay']['harmonic_freq'].get(),
            harmonic_amp=self.phases['decay']['harmonic_amp'].get(),
            duration=self.phases['decay']['duration'].get()
        )
        
        # Generate each phase
        attack = self.generate_phase_sound(attack_params, sample_rate)
        sustain = self.generate_phase_sound(sustain_params, sample_rate)
        decay = self.generate_phase_sound(decay_params, sample_rate)
        
        # Smoothly concatenate the phases using small crossfade
        crossfade_samples = int(0.001 * sample_rate)  # 1ms crossfade
        
        # Create crossfade windows
        fade_in = np.linspace(0, 1, crossfade_samples)
        fade_out = np.linspace(1, 0, crossfade_samples)
        
        # Apply crossfades between phases
        sound = np.concatenate([
            attack[:-crossfade_samples],
            attack[-crossfade_samples:] * fade_out + sustain[:crossfade_samples] * fade_in,
            sustain[crossfade_samples:-crossfade_samples],
            sustain[-crossfade_samples:] * fade_out + decay[:crossfade_samples] * fade_in,
            decay[crossfade_samples:]
        ])
        
        # Apply reverb if enabled
        if self.effects['reverb_amount'].get() > 0:
            reverb_samples = int(self.effects['reverb_decay'].get() * sample_rate)
            decay = np.exp(-np.linspace(0, 5, reverb_samples))
            reverb = np.convolve(sound, decay)[:len(sound)] * self.effects['reverb_amount'].get()
            
            # Add reverb while preserving original amplitudes
            sound = sound + reverb
            
            # Only normalize if we actually detect clipping
            max_amplitude = np.max(np.abs(sound))
            if max_amplitude > 1.0:
                sound = sound / max_amplitude
    
        return (sound * 32767).astype(np.int16)

    def create_playback_controls(self):
        control_frame = ttk.Frame(self.main_frame)
        control_frame.grid(row=5, column=0, columnspan=4, pady=10)  # Updated row position
        
        ttk.Button(control_frame, text="Play Sound", command=self.play_sound).grid(row=0, column=0, padx=5)
        ttk.Button(control_frame, text="Save Sound", command=self.save_sound).grid(row=0, column=1, padx=5)

    def play_sound(self):
        import tempfile
        sound_data = self.generate_sound()
        
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as temp_file:
            temp_filename = temp_file.name
            with wave.open(temp_filename, 'w') as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(44100)
                wav_file.writeframes(sound_data.tobytes())
        
        try:
            pygame.mixer.music.load(temp_filename)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                pygame.time.wait(100)
        finally:
            pygame.mixer.music.unload()
            try:
                os.remove(temp_filename)
            except Exception:
                pass

    def save_sound(self):
        sound_data = self.generate_sound()
        filename = filedialog.asksaveasfilename(
            defaultextension=".wav",
            filetypes=[("WAV files", "*.wav"), ("All files", "*.*")]
        )
        
        if filename:
            with wave.open(filename, 'w') as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(44100)
                wav_file.writeframes(sound_data.tobytes())

if __name__ == "__main__":
    root = tk.Tk()
    app = SoundGeneratorApp(root)
    root.mainloop()