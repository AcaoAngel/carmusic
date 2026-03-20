"""
car_music — Music library manager for car USB drives.

Organizes, tags, and syncs your music collection to a USB drive
optimized for car stereo playback (tested on BMW 530 2010 iDrive).

Main commands (run `cm --help` for full usage):
    cm download   Download music from YouTube (single URL or full queue)
    cm import     Import existing MP3 files from any folder
    cm tag        Identify files, write ID3 tags, move to library
    cm review     Manually resolve files that couldn't be auto-tagged
    cm sync       Copy library to USB drive
    cm status     Show library state and configuration warnings
"""

__version__ = "0.1.0"
