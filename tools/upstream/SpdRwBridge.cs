// DDR5 Timing Studio <-> SPD-Reader-Writer Core bridge (x86, .NET Framework 4.x).
// Uses the unmodified upstream spdrwcore.dll (1a2m3/SPD-Reader-Writer, GPL-3.0).
// Output is a simple line protocol: TOKEN value.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;
using SpdReaderWriterCore;

internal static class SpdRwBridge
{
    private static Arduino.SerialPortSettings Settings(int baud)
    {
        return new Arduino.SerialPortSettings(baud <= 0 ? 115200 : baud, true, true, 10);
    }

    private static Arduino Open(string port, int baud)
    {
        Arduino a = new Arduino(Settings(baud), port);
        if (!a.Connect())
            throw new Exception("Could not connect to " + port + " (" + a.PortName + ")");
        return a;
    }

    private static void Close(Arduino a)
    {
        if (a == null) return;
        try { a.Disconnect(); } catch { }
        try { a.Dispose(); } catch { }
    }

    private static void RequireArgs(string[] args, int min)
    {
        if (args.Length < min)
            throw new ArgumentException("Not enough arguments");
    }

    private static int Main(string[] args)
    {
        try { Console.OutputEncoding = Encoding.UTF8; } catch { }
        Arduino a = null;
        try
        {
            string cmd = args.Length > 0 ? args[0].ToLowerInvariant() : "help";
            if (cmd == "help")
            {
                Console.WriteLine("SpdRwBridge: find | info PORT [BAUD] | scan PORT [BAUD] | identify PORT ADDR [BAUD] | read PORT ADDR FILE [BAUD] | write PORT ADDR FILE [BAUD] | rswp-status PORT ADDR [BAUD] | rswp-set PORT ADDR BLOCK [BAUD] | rswp-clear PORT ADDR [BAUD]");
                return 0;
            }
            if (cmd == "find")
            {
                // Arduino.Find uses the upstream implementation (tests each serial port).
                Arduino[] found = Arduino.Find(Settings(115200));
                Console.WriteLine("COUNT " + found.Length);
                foreach (Arduino d in found)
                    Console.WriteLine("PORT " + d.PortName);
                return 0;
            }
            RequireArgs(args, 2);
            string port = args[1];
            int baud = 115200;
            if (cmd == "info")
            {
                if (args.Length > 2) baud = int.Parse(args[2]);
                a = Open(port, baud);
                Console.WriteLine("CONNECTED 1");
                Console.WriteLine("PORT " + a.PortName);
                Console.WriteLine("VERSION " + a.FirmwareVersion);
                byte support = 0;
                try { support = a.RswpTypeSupport; } catch { }
                Console.WriteLine("RSWP_SUPPORT " + support);
                return 0;
            }
            if (cmd == "scan")
            {
                if (args.Length > 2) baud = int.Parse(args[2]);
                a = Open(port, baud);
                byte[] addrs = a.Scan();
                Console.WriteLine("COUNT " + addrs.Length);
                foreach (byte x in addrs)
                    Console.WriteLine("ADDR " + x);
                return 0;
            }
            if (cmd == "identify")
            {
                RequireArgs(args, 3);
                byte addr = byte.Parse(args[2]);
                if (args.Length > 3) baud = int.Parse(args[3]);
                a = Open(port, baud);
                a.I2CAddress = addr;
                Spd.RamType type = Spd.GetRamType(a);
                Console.WriteLine("ADDR " + addr);
                Console.WriteLine("RAMTYPE " + type);
                Console.WriteLine("SIZE " + a.MaxSpdSize);
                Console.WriteLine("DDR5 " + (a.DetectDdr5() ? 1 : 0));
                Console.WriteLine("DDR4 " + (a.DetectDdr4() ? 1 : 0));
                return 0;
            }
            if (cmd == "read")
            {
                RequireArgs(args, 4);
                byte addr = byte.Parse(args[2]);
                string file = args[3];
                if (args.Length > 4) baud = int.Parse(args[4]);
                a = Open(port, baud);
                a.I2CAddress = addr;
                ushort size = a.MaxSpdSize;
                if (size == 0) throw new Exception("Unable to determine SPD size at address " + addr);
                byte[] data = new byte[size];
                for (int off = 0; off < size; off += 32)
                {
                    byte[] chunk = Eeprom.Read(a, (ushort)off, 32);
                    int n = Math.Min(32, size - off);
                    Array.Copy(chunk, 0, data, off, n);
                }
                File.WriteAllBytes(file, data);
                Console.WriteLine("READ " + data.Length);
                Console.WriteLine("FILE " + file);
                return 0;
            }
            if (cmd == "write")
            {
                RequireArgs(args, 4);
                byte addr = byte.Parse(args[2]);
                string file = args[3];
                if (args.Length > 4) baud = int.Parse(args[4]);
                if (!File.Exists(file)) throw new FileNotFoundException("File not found", file);
                byte[] wanted = File.ReadAllBytes(file);
                if (wanted.Length != 1024 || wanted[2] != 0x12)
                    throw new Exception("DDR5 SPD file must be 1024 bytes with type 0x12");
                a = Open(port, baud);
                a.I2CAddress = addr;
                if (a.MaxSpdSize != 1024) throw new Exception("Not a DDR5 SPD (size " + a.MaxSpdSize + ")");
                byte[] current = new byte[1024];
                for (int off = 0; off < 1024; off += 32)
                {
                    byte[] chunk = Eeprom.Read(a, (ushort)off, 32);
                    Array.Copy(chunk, 0, current, off, 32);
                }
                int changed = 0, pages = 0, written = 0;
                for (int off = 0; off < 1024; off += 16)
                {
                    bool same = true;
                    for (int j = 0; j < 16; j++)
                        if (current[off + j] != wanted[off + j]) { same = false; changed++; }
                    if (same) continue;
                    byte[] page = new byte[16];
                    Array.Copy(wanted, off, page, 0, 16);
                    if (!Eeprom.Write(a, (ushort)off, page))
                        throw new Exception("Unable to write page at offset " + off);
                    pages++; written += 16;
                }
                bool verified = true;
                if (pages > 0)
                {
                    for (int off = 0; off < 1024 && verified; off += 32)
                    {
                        byte[] chunk = Eeprom.Read(a, (ushort)off, 32);
                        for (int j = 0; j < 32; j++)
                            if (chunk[j] != wanted[off + j]) { verified = false; break; }
                    }
                }
                Console.WriteLine("CHANGED " + changed);
                Console.WriteLine("PAGES " + pages);
                Console.WriteLine("WRITTEN " + written);
                Console.WriteLine("VERIFIED " + (verified ? 1 : 0));
                return verified ? 0 : 2;
            }
            if (cmd == "rswp-status" || cmd == "rswp-set" || cmd == "rswp-clear")
            {
                RequireArgs(args, 3);
                byte addr = byte.Parse(args[2]);
                byte block = 0;
                int baudIndex;
                if (cmd == "rswp-set")
                {
                    RequireArgs(args, 4);
                    block = byte.Parse(args[3]);
                    baudIndex = 4;
                }
                else baudIndex = 3;
                if (args.Length > baudIndex) baud = int.Parse(args[baudIndex]);
                a = Open(port, baud);
                a.I2CAddress = addr;
                if (cmd == "rswp-status")
                {
                    StringBuilder bits = new StringBuilder();
                    int masked = 0;
                    for (byte b = 0; b < 16; b++)
                    {
                        bool protectedBlock = false;
                        try { protectedBlock = Eeprom.GetRswp(a, b); } catch { protectedBlock = false; }
                        if (protectedBlock) { masked |= (1 << b); bits.Append('1'); } else bits.Append('0');
                    }
                    byte support = 0;
                    try { support = a.RswpTypeSupport; } catch { }
                    Console.WriteLine("RSWP_MASK " + masked);
                    Console.WriteLine("RSWP_BITS " + bits.ToString());
                    Console.WriteLine("RSWP_SUPPORT " + support);
                    return 0;
                }
                if (cmd == "rswp-set")
                {
                    if (block > 15) throw new ArgumentOutOfRangeException("block", "Block must be 0..15 for DDR5");
                    bool ok = Eeprom.SetRswp(a, block);
                    Console.WriteLine("RESULT " + (ok ? 1 : 0));
                    return ok ? 0 : 2;
                }
                bool cleared = Eeprom.ClearRswp(a);
                Console.WriteLine("RESULT " + (cleared ? 1 : 0));
                return cleared ? 0 : 2;
            }
            Console.WriteLine("ERROR unknown command " + cmd);
            return 3;
        }
        catch (Exception ex)
        {
            Console.WriteLine("ERROR " + ex.Message.Replace('\r', ' ').Replace('\n', ' '));
            return 1;
        }
        finally
        {
            Close(a);
        }
    }
}
