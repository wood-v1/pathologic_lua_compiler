-- To run the script in the game, compile it with the command 
-- python .\compiler.py .\examples\hello_world.lua -o .\out --pathologic-re <path to pathologic_re>
-- Place the compiled hello_world.bin file in the /data/Scripts folder, 
-- And then execute the command in the in-game console:
-- effect player hello_world.bin
maintask HelloWorld do

  function init() -> void
    native.Trace("Sayn baina, Udurgh!")
    return
  end

end
