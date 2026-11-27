import React from "react";
import { createBrowserRouter } from "react-router-dom";
import Checkout from "./pages/Checkout";
import Home from "./pages/Home";
import Order from "./pages/Order";

const cart = { items: [{ id: 1 }, { id: 2 }] };

export default createBrowserRouter([
  { path: "/", element: <Home /> },
  { path: "/checkout", element: <Checkout cart={cart} /> },
  { path: "/orders/:id", element: <Order /> },
]);
