import React from "react";
import { createBrowserRouter } from "react-router-dom";
import Checkout from "./pages/Checkout";
import Home from "./pages/Home";

const cart = { items: [{ id: 1 }, { id: 2 }] };

export default createBrowserRouter([
  { path: "/", element: <Home /> },
  { path: "/checkout", element: <Checkout cart={cart} /> },
]);
